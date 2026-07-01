"""记忆分槽并行检索 — 四类独立召回 + 汇总评分 + 冲突抑制。"""

from __future__ import annotations

from vector_store.base import VectorCollection
from model.embedders import BaseEmbedder
from memory.scorer import MemoryScorer, MemoryCandidate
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
        for mem_type, collection in self.collections.items():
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

                candidate = MemoryCandidate(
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
                )
                all_candidates.append(candidate)

        # 2. 汇总评分
        self.scorer.score_all(all_candidates, query_emb)

        # 3. 同类别内冲突抑制
        self._suppress_conflicts(all_candidates)

        # 4. 重新排序 + 截取
        all_candidates.sort(key=lambda c: c.final_score, reverse=True)
        return all_candidates[:final_n]

    def _suppress_conflicts(self, candidates: list[MemoryCandidate]):
        """在同一类别内，对相似度 > threshold 的 pair 做 boost/suppress。"""
        threshold = self.config.conflict_similarity_threshold
        boost = self.config.boost_factor
        suppress = self.config.suppress_factor

        by_type: dict[str, list[MemoryCandidate]] = {}
        for c in candidates:
            by_type.setdefault(c.type, []).append(c)

        for mem_type, group in by_type.items():
            for i in range(len(group)):
                for j in range(i + 1, len(group)):
                    if (group[i].cosine_similarity > threshold and
                            group[j].cosine_similarity > threshold):
                        if group[i].timestamp > group[j].timestamp:
                            group[i].final_score *= boost
                            group[j].final_score *= suppress
                        else:
                            group[j].final_score *= boost
                            group[i].final_score *= suppress

    def _check_evergreen(self, file_path: str) -> bool:
        """检查是否蒸馏常青条目。"""
        return "core" in file_path.lower()
