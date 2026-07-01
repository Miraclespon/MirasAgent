"""记忆评分模块 — Relevance + Recency + Importance 公式。"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime

from memory.config import MemoryConfig


@dataclass
class MemoryCandidate:
    """检索候选条目，携带向量检索结果 + 文件元数据。"""
    id: str                         # 向量库 id
    file_path: str                  # .md 文件相对路径，如 "user/user_1.md"
    body: str                       # 记忆正文内容
    type: str                       # user / feedback / project / reference
    name: str                       # frontmatter name
    description: str                # frontmatter description
    time: str                       # frontmatter time，如 "2026年7月1号"
    timestamp: float                # frontmatter timestamp (epoch)
    is_evergreen: bool = False      # 是否蒸馏常青条目
    cosine_similarity: float = 0.0  # 向量余弦相似度
    relevance_score: float = 0.0
    recency_score: float = 0.0
    importance_score: float = 1.0
    final_score: float = 0.0


class MemoryScorer:
    """计算记忆候选的综合分数。

    Score = w1 × Relevance + w2 × Recency + w3 × Importance
    """

    def __init__(self, config: MemoryConfig | None = None):
        self.config = config or MemoryConfig()

    def score_one(
        self, candidate: MemoryCandidate, query_embedding: list[float] | None = None
    ) -> float:
        """计算单条候选的最终分数。"""
        relevance = candidate.cosine_similarity
        recency = self._calc_recency(candidate)
        importance = self._calc_importance(candidate)

        candidate.relevance_score = relevance
        candidate.recency_score = recency
        candidate.importance_score = importance
        candidate.final_score = (
            self.config.relevance_weight * relevance
            + self.config.recency_weight * recency
            + self.config.importance_weight * importance
        )
        return candidate.final_score

    def _calc_recency(self, candidate: MemoryCandidate) -> float:
        """指数衰减：exp(-ln(2) / half_life * age_days)。常青条目 = 1.0。"""
        if candidate.is_evergreen:
            return 1.0
        try:
            age_days = (datetime.now().timestamp() - candidate.timestamp) / 86400.0
        except Exception:
            age_days = 0.0
        if age_days < 0:
            age_days = 0.0
        half_life = self.config.recency_half_life_days
        return math.exp(-math.log(2) / half_life * age_days)

    def _calc_importance(self, candidate: MemoryCandidate) -> float:
        """常青条目 × 1.5，普通条目 × 1.0。"""
        if candidate.is_evergreen:
            return self.config.evergreen_importance_boost
        return 1.0

    def score_all(
        self, candidates: list[MemoryCandidate],
        query_embedding: list[float] | None = None,
    ) -> list[MemoryCandidate]:
        """批量评分并排序（降序）。"""
        for c in candidates:
            self.score_one(c, query_embedding)
        candidates.sort(key=lambda c: c.final_score, reverse=True)
        return candidates
