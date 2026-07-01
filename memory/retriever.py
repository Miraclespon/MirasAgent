"""记忆分槽并行检索 — 四类独立召回 + 汇总评分。"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed

from vector_store.base import VectorCollection
from model.embedders import BaseEmbedder
from type.memory_types import MemoryCandidate
from memory.scorer import MemoryScorer
from memory.store import read_memory_frontmatter
from memory.config import MemoryConfig
from memory.lock import RWLock


class MemoryRetriever:
    """分槽并行检索：四类各取 top-k，汇总 score_all()，返回 Top-N。

    检索操作持读锁，多读者可并行。
    """

    def __init__(
        self,
        collections: dict[str, VectorCollection],
        embedder: BaseEmbedder,
        rwlock: RWLock,
        scorer: MemoryScorer | None = None,
        config: MemoryConfig | None = None,
    ):
        self.collections = collections
        self.embedder = embedder
        self.rwlock = rwlock
        self.scorer = scorer or MemoryScorer(config)
        self.config = config or MemoryConfig()

    def retrieve(
        self, query: str,
        top_k_per_category: int | None = None,
        final_n: int | None = None,
    ) -> list[MemoryCandidate]:
        with self.rwlock.read_lock(timeout=10.0):
            return self._retrieve_unsafe(query, top_k_per_category, final_n)

    def _query_one_category(
        self, mem_type: str, collection: VectorCollection,
        query_emb: list[float], top_k: int,
    ) -> list[MemoryCandidate]:
        """查询单个类别，返回候选列表。"""
        candidates: list[MemoryCandidate] = []
        result = collection.query(query_emb, n_results=top_k)
        for i, vid in enumerate(result.ids):
            meta = result.metadatas[i] if result.metadatas else {}
            dist = result.distances[i] if result.distances else 1.0

            file_path = meta.get("file_path", "")
            fm = {}
            try:
                fm = read_memory_frontmatter(file_path)
            except Exception:
                pass

            candidates.append(MemoryCandidate(
                id=vid,
                file_path=file_path,
                body=result.documents[i] if result.documents else "",
                type=mem_type,
                name=fm.get("name", meta.get("name", "")),
                description=fm.get("description", meta.get("description", "")),
                time=fm.get("time", meta.get("time", "")),
                timestamp=fm.get("timestamp", meta.get("timestamp", 0.0)),
                is_evergreen=self._check_evergreen(file_path),
                cosine_similarity=1.0 - dist,
            ))
        return candidates

    def _retrieve_unsafe(
        self, query: str,
        top_k_per_category: int | None,
        final_n: int | None,
    ) -> list[MemoryCandidate]:
        top_k = top_k_per_category or self.config.top_k_per_category
        final_n = final_n or self.config.final_top_n
        query_emb = self.embedder.encode_single(query)

        # 1. 四类并行召回
        all_candidates: list[MemoryCandidate] = []
        with ThreadPoolExecutor(max_workers=4) as executor:
            futures = {
                executor.submit(
                    self._query_one_category, mt, col, query_emb, top_k,
                ): mt
                for mt, col in self.collections.items()
            }
            for future in as_completed(futures):
                all_candidates.extend(future.result())

        # 2. 汇总评分
        self.scorer.score_all(all_candidates, query_emb)

        # 3. 排序 + 截取
        all_candidates.sort(key=lambda c: c.final_score, reverse=True)
        return all_candidates[:final_n]

    def _check_evergreen(self, file_path: str) -> bool:
        """检查是否蒸馏常青条目。"""
        return "core" in file_path.lower()

    @staticmethod
    def format_for_injection(candidates: list[MemoryCandidate]) -> str:
        """将检索到的记忆候选格式化为可注入 prompt 的 XML 字符串。"""
        if not candidates:
            return ""
        from utils.utils import create_xml

        lines = [f"[{m.type}] {m.description}: {m.body}" for m in candidates]
        return create_xml("relevant_memories", lines=lines)

    def retrieve_for_system_prompt(self, messages: list[dict]) -> str | None:
        """从消息列表中提取最后一条用户消息，检索并格式化记忆。

        封装了"找最后用户消息 → 检索 → 格式化"三个步骤。
        返回可直接注入 system prompt 的字符串，无结果时返回 None。
        """
        # 1.最后用户消息 就是 最新的消息
        last_user = ""
        for m in reversed(messages):
            if m.get("role") == "user":
                c = m.get("content", "")
                if isinstance(c, str):
                    last_user = c
                elif isinstance(c, list) and c and isinstance(c[0], dict):
                    last_user = c[0].get("text", "")
                break
        if not last_user.strip():
            return None
        try:
            # 2.四类向量库分槽并行检索
            candidates = self.retrieve(last_user)
            # 3.格式化为 <relevant_memories> XML。
            return self.format_for_injection(candidates) if candidates else None
        except Exception:
            return None
