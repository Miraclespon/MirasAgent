"""
技能向量检索：编码 query 并从 Chroma 中检索 top-K 候选。
"""

from __future__ import annotations

from typing import Dict, List, Any

from skills.skill_encoder import SkillEncoder
from skills.skill_format import format_query
from vector_store.base import VectorCollection


class SkillRetriever:
    """Embedding 检索器，从向量索引中召回候选技能。"""

    def __init__(self, encoder: SkillEncoder, collection: VectorCollection):
        self.encoder = encoder
        self.collection = collection

    def retrieve(self, query: str, top_k: int = 50) -> List[Dict[str, Any]]:
        """
        编码 query 并检索 top-K 技能。

        返回: [{"skill_id", "name", "description", "file_path",
                "source", "distance"}, ...]
        """
        formatted = format_query(query)
        q_emb = self.encoder.encode_single(formatted)

        results = self.collection.query(
            query_embedding=q_emb,
            n_results=top_k,
            where={"active": True},
        )

        candidates = []
        ids = results.ids or []
        distances = results.distances or []
        metadatas = results.metadatas or []

        for i, skill_id in enumerate(ids):
            meta = metadatas[i] if i < len(metadatas) else {}
            dist = distances[i] if i < len(distances) else 1.0
            candidates.append({
                "skill_id": skill_id,
                "name": meta.get("name", skill_id),
                "description": meta.get("description", ""),
                "file_path": meta.get("file_path", ""),
                "source": meta.get("source", ""),
                "distance": dist,
            })

        return candidates
