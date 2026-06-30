"""
SkillRouter 编排层：串联检索、重排、参数提取。
"""

from __future__ import annotations

from typing import Dict, Optional, Callable

from common.log import logger
from type.skills_types import RouteResult, RankedSkill, SkillEntry, ParamDef
from skills.skill_loader import SkillLoader
from skills.skill_encoder import SkillEncoder
from skills.skill_indexer import SkillIndexer
from skills.skill_retriever import SkillRetriever
from skills.skill_reranker import SkillReranker
from skills.param_mapper import ParameterMapper


class SkillRouter:
    """SkillRouter 编排层，管理完整的技能路由流水线。"""

    def __init__(
        self,
        builtin_dir: str = ".skills",
        custom_dir: Optional[str] = None,
        embed_model_path: str = "pipizhao/SkillRouter-Embedding-0.6B",
        rerank_model_path: str = "pipizhao/SkillRouter-Reranker-0.6B",
        index_dir: str = ".skills_index",
        llm_call: Optional[Callable[[str], str]] = None,
        device: str = "auto",
    ):
        self.builtin_dir = builtin_dir
        self.custom_dir = custom_dir
        self.embed_model_path = embed_model_path
        self.rerank_model_path = rerank_model_path

        self.loader = SkillLoader()
        self.encoder = SkillEncoder(embed_model_path, device=device)
        self.indexer = SkillIndexer(self.encoder, persist_dir=index_dir)
        self.retriever = SkillRetriever(self.encoder, self.indexer)

        self._reranker: Optional[SkillReranker] = None
        self._rerank_model_path = rerank_model_path
        self._device = device

        self.param_mapper = ParameterMapper(
            llm_call or self._default_llm
        )

        self._skill_map: Dict[str, SkillEntry] = {}

    @property
    def reranker(self) -> SkillReranker:
        if self._reranker is None:
            self._reranker = SkillReranker(
                self._rerank_model_path, device=self._device
            )
        return self._reranker

    def startup(self) -> None:
        """启动时初始化：加载技能 + 同步索引。"""
        logger.info("[SkillRouter] 启动中...")

        self._skill_map = self.loader.load_all_skills(
            builtin_dir=self.builtin_dir,
            custom_dir=self.custom_dir,
        )
        logger.info(f"[SkillRouter] 加载 {len(self._skill_map)} 个技能")

        self.indexer.sync(self._skill_map)
        logger.info(
            f"[SkillRouter] 索引中就绪 {self.indexer.count_active()} 个活跃技能"
        )

    def route(self, query: str) -> RouteResult:
        """
        路由查询到最佳匹配技能。

        流程：检索 top-50 → 重排 top-5 → 参数提取
        """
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
        """运行时添加新技能并立即索引。"""
        self._skill_map[skill_id] = entry
        self.indexer.add_skill(skill_id, entry)
        logger.info(f"[SkillRouter] 已添加技能: {skill_id}")

    def remove_skill(self, skill_id: str, hard: bool = False) -> None:
        """运行时删除技能。默认软删除。"""
        if hard:
            self.indexer.remove_skill(skill_id)
        else:
            self.indexer.deactivate_skill(skill_id)
        if skill_id in self._skill_map:
            del self._skill_map[skill_id]
        logger.info(f"[SkillRouter] 已{'硬' if hard else '软'}删除: {skill_id}")

    def rebuild_index(self) -> None:
        """全量重建索引。"""
        self.indexer.build_index(self._skill_map)
        logger.info("[SkillRouter] 索引已全量重建")

    @staticmethod
    def _default_llm(prompt: str) -> str:
        logger.warning(
            "[SkillRouter] 未注入 LLM 调用函数，参数提取将返回空"
        )
        return "{}"
