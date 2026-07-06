"""
SkillRouter 编排层：串联检索、重排、参数提取。

支持 local / remote 两种后端，通过 config 中的 EMBED_BACKEND / RERANK_BACKEND 切换。
"""

from __future__ import annotations

from typing import Dict, Optional, Callable

from common.log import logger
from type.skills_types import RouteResult, RankedSkill, SkillEntry, ParamDef
from skills.skill_loader import SkillLoader
from skills.skill_indexer import SkillIndexer
from skills.skill_retriever import SkillRetriever
from skills.param_mapper import ParameterMapper
from model.embedders import BaseEmbedder, RemoteEmbedder
from model.rerankers import BaseReranker, LLMReranker
from vector_store.chroma_store import ChromaVectorStore


def _default_llm(prompt: str) -> str:
    """未注入 LLM 时的默认回退——返回空 JSON。"""
    return "{}"



class SkillRouter:
    """SkillRouter 编排层，管理完整的技能路由流水线。"""

    def __init__(
        self,
        embedder: Optional[BaseEmbedder] = None,
        reranker: Optional[BaseReranker] = None,
        builtin_dir: str = ".skills",
        custom_dir: Optional[str] = None,
        index_dir: str = ".skills_index",
        llm_call: Optional[Callable[[str], str]] = None,
    ):
        self.builtin_dir = builtin_dir
        self.custom_dir = custom_dir
        self.index_dir = index_dir

        self.loader = SkillLoader()

        # Embedding 后端
        self._embedder = embedder
        if self._embedder is None:
            raise ValueError(
                "必须提供 embedder。"
                "使用 create_embedder() 或 create_local_embedder() 创建。"
            )

        # Encoder 门面
        from skills.skill_encoder import SkillEncoder
        self.encoder = SkillEncoder(self._embedder)

        # 索引管理器（在 startup() 中初始化）
        self.indexer = None

        # 检索器（在 startup() 中初始化）
        self.retriever = None

        # Reranker 后端（可延迟）
        self._reranker = reranker
        self._llm_call = llm_call

        # 参数提取器
        self.param_mapper = ParameterMapper(
            llm_call or _default_llm
        )

        self._skill_map: Dict[str, SkillEntry] = {}

    @property
    def reranker(self):
        from skills.skill_reranker import SkillReranker
        if self._reranker is None:
            if self._llm_call:
                self._reranker = LLMReranker(self._llm_call)
            else:
                raise RuntimeError(
                    "未配置 Reranker。请提供 reranker 或 llm_call 参数。"
                )
        return SkillReranker(self._reranker)

    def startup(self) -> None:
        """启动时初始化：创建向量库 + 加载技能 + 同步索引。"""
        logger.debug("[SkillRouter] 启动中...")
        logger.debug(
            f"[SkillRouter] Embedding: {type(self._embedder).__name__}, "
            f"Reranker: {type(self._reranker).__name__ if self._reranker else 'lazy'}"
        )

        vector_store = ChromaVectorStore(persist_dir=str(self.index_dir))
        skills_col = vector_store.get_or_create_collection("skills")
        self.indexer = SkillIndexer(encoder=self.encoder, collection=skills_col)
        self.retriever = SkillRetriever(encoder=self.encoder, collection=skills_col)

        self._skill_map = self.loader.load_all_skills(
            builtin_dir=self.builtin_dir,
            custom_dir=self.custom_dir,
        )
        logger.debug(f"[SkillRouter] 加载 {len(self._skill_map)} 个技能")

        self.indexer.sync(self._skill_map)
        logger.debug(
            f"[SkillRouter] 索引中就绪 {self.indexer.count_active()} 个活跃技能"
        )

    def route(self, query: str) -> RouteResult:
        """路由：检索 top-50 → 重排 top-5 → 参数提取。"""
        top_50 = self.retriever.retrieve(query, top_k=50)
        if not top_50:
            return RouteResult()

        for c in top_50[:20]:
            sid = c["skill_id"]
            entry = self._skill_map.get(sid)
            if entry:
                c["body"] = entry.skill.content

        ranked = self.reranker.rerank(query, top_50[:20], top_n=5)
        if not ranked:
            return RouteResult()

        best = ranked[0]
        entry = self._skill_map.get(best["skill_id"])
        if entry and entry.packageInfo:
            params = self.param_mapper.extract(
                query, entry.packageInfo.params
            )
        else:
            params = {}

        candidates = [
            RankedSkill(
                skill_id=r["skill_id"],
                name=r["name"],
                score=r["score"],
                metadata=r.get("metadata", {}),
            )
            for r in ranked
        ]

        return RouteResult(
            skill=entry,
            params=params,
            candidates=candidates,
            score=best["score"],
        )

    def add_skill(self, skill_id: str, entry: SkillEntry) -> None:
        self._skill_map[skill_id] = entry
        self.indexer.add_skill(skill_id, entry)
        logger.debug(f"[SkillRouter] 已添加技能: {skill_id}")

    def remove_skill(self, skill_id: str, hard: bool = False) -> None:
        if hard:
            self.indexer.remove_skill(skill_id)
        else:
            self.indexer.deactivate_skill(skill_id)
        if skill_id in self._skill_map:
            del self._skill_map[skill_id]
        logger.debug(f"[SkillRouter] 已{'硬' if hard else '软'}删除: {skill_id}")

    def rebuild_index(self) -> None:
        self.indexer.build_index(self._skill_map)
        logger.debug("[SkillRouter] 索引已全量重建")


_skill_router_initialized = False


def init_skill_router():
    """创建 SkillRouter，启动向量索引，注入到 PromptBuilder 的 skill 匹配链。

    如果技能数量低于阈值，跳过向量索引，直接全量注入 prompt。
    """
    global _skill_router_initialized
    if _skill_router_initialized:
        return

    from config import (
        BUILTIN_SKILLS_DIR, SKILLS_INDEX_DIR, EMBED_MODEL_PATH,
        RERANK_MODEL_PATH, EMBED_BACKEND, RERANK_BACKEND,
    )
    from skills.config import SKILL_ROUTER_MIN_COUNT
    from prompt.prompt import get_builder

    # 先加载技能列表，判断是否够多到需要路由
    loader = SkillLoader()
    skill_map = loader.load_all_skills(
        builtin_dir=str(BUILTIN_SKILLS_DIR),
        custom_dir=None,
    )
    logger.debug(f"[SkillRouter] 发现 {len(skill_map)} 个技能，阈值 {SKILL_ROUTER_MIN_COUNT}")

    builder = get_builder()
    builder.set_skill_map(skill_map)

    if len(skill_map) < SKILL_ROUTER_MIN_COUNT:
        logger.debug("[SkillRouter] 技能数低于阈值，跳过索引，全量注入 prompt")
        _skill_router_initialized = True
        return

    if EMBED_BACKEND == "remote":
        from config import EMBED_API_URL, EMBED_API_KEY, EMBED_MODEL_NAME, EMBED_API_FORMAT
        from model.embedders import RemoteEmbedder
        embedder = RemoteEmbedder(EMBED_API_URL, EMBED_API_KEY, EMBED_MODEL_NAME, api_format=EMBED_API_FORMAT)
    else:
        from skills.skill_encoder import LocalEmbedder
        embedder = LocalEmbedder(str(EMBED_MODEL_PATH))

    if RERANK_BACKEND == "remote":
        from config import RERANK_API_URL, RERANK_API_KEY, RERANK_MODEL_NAME
        from model.rerankers import RemoteReranker
        reranker = RemoteReranker(RERANK_API_URL, RERANK_API_KEY, RERANK_MODEL_NAME)
    elif RERANK_BACKEND == "llm":
        from config import client, MODEL
        def llm_call(prompt):
            resp = client.messages.create(model=MODEL, max_tokens=1024,
                                          messages=[{"role": "user", "content": prompt}])
            for block in resp.content:
                if block.type == "text":
                    return block.text
            return ""
        from model.rerankers import LLMReranker
        reranker = LLMReranker(llm_call)
    else:
        from skills.skill_reranker import LocalReranker
        reranker = LocalReranker(str(RERANK_MODEL_PATH))

    router = SkillRouter(
        embedder=embedder, reranker=reranker,
        builtin_dir=str(BUILTIN_SKILLS_DIR), index_dir=str(SKILLS_INDEX_DIR),
    )
    # 注入已加载的 skill_map，避免重复加载
    router._skill_map = skill_map
    router.startup()
    builder.set_skill_provider(router.route)
    builder.set_skill_map(router._skill_map)
    _skill_router_initialized = True
