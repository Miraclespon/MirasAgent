"""本地 JSON 向量存储实现 — 适用于记忆系统的轻量模式 A。"""

from __future__ import annotations

import json
import math
from pathlib import Path
from vector_store.base import (
    VectorStore, VectorCollection, QueryResult, Metadata,
)


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    """纯 Python 余弦相似度计算。"""
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(x * x for x in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


class JSONVectorCollection(VectorCollection):
    """基于单个 index.json 文件的向量集合。

    每个 collection 对应一个 .json 文件，结构为：
    {"entries": [{"id": str, "embedding": [float], "document": str, "metadata": dict}]}
    """

    def __init__(self, file_path: str, name: str, metric: str = "cosine"):
        self._path = Path(file_path)
        self._name = name
        self._metric = metric
        self._ensure_file()

    @property
    def name(self) -> str:
        return self._name

    @property
    def metric(self) -> str:
        return self._metric

    def _ensure_file(self):
        if not self._path.exists():
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text('{"entries": []}', encoding="utf-8")

    def _load(self) -> list[dict]:
        data = json.loads(self._path.read_text(encoding="utf-8"))
        return data.get("entries", [])

    def _save(self, entries: list[dict]):
        self._path.write_text(
            json.dumps({"entries": entries}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def add(
        self, ids: list[str], embeddings: list[list[float]],
        documents: list[str], metadatas: list[Metadata] | None = None,
    ) -> None:
        entries = self._load()
        existing_ids = {e["id"] for e in entries}
        for i, eid in enumerate(ids):
            if eid in existing_ids:
                continue
            entries.append({
                "id": eid,
                "embedding": embeddings[i],
                "document": documents[i],
                "metadata": metadatas[i] if metadatas else {},
            })
        self._save(entries)

    def query(
        self, query_embedding: list[float], n_results: int = 10,
        where: Metadata | None = None,
    ) -> QueryResult:
        entries = self._load()
        if where is not None:
            entries = [e for e in entries
                       if all(e.get("metadata", {}).get(k) == v for k, v in where.items())]
        scored = []
        for entry in entries:
            sim = _cosine_similarity(query_embedding, entry["embedding"])
            scored.append((sim, entry))
        scored.sort(key=lambda x: x[0], reverse=True)
        top = scored[:n_results]
        return QueryResult(
            ids=[e["id"] for _, e in top],
            documents=[e["document"] for _, e in top],
            metadatas=[e.get("metadata") for _, e in top],
            embeddings=[e["embedding"] for _, e in top],
            distances=[1.0 - s for s, _ in top],
        )

    def get(self, where: Metadata | None = None) -> QueryResult:
        entries = self._load()
        if where is not None:
            entries = [e for e in entries
                       if all(e.get("metadata", {}).get(k) == v for k, v in where.items())]
        return QueryResult(
            ids=[e["id"] for e in entries],
            documents=[e["document"] for e in entries],
            metadatas=[e.get("metadata") for e in entries],
            embeddings=[e["embedding"] for e in entries],
            distances=None,
        )

    def update(
        self, ids: list[str], metadatas: list[Metadata] | None = None,
        documents: list[str] | None = None,
    ) -> None:
        entries = self._load()
        for entry in entries:
            if entry["id"] in ids:
                idx = ids.index(entry["id"])
                if metadatas and idx < len(metadatas):
                    entry["metadata"] = metadatas[idx]
                if documents and idx < len(documents):
                    entry["document"] = documents[idx]
        self._save(entries)

    def delete(self, ids: list[str]) -> None:
        entries = self._load()
        self._save([e for e in entries if e["id"] not in ids])

    def count(self, where: Metadata | None = None) -> int:
        entries = self._load()
        if where is not None:
            entries = [e for e in entries
                       if all(e.get("metadata", {}).get(k) == v for k, v in where.items())]
        return len(entries)


class JSONVectorStore(VectorStore):
    """基于本地 JSON 文件的向量存储实例。

    每个 collection 对应 base_dir 下的一个 {name}/index.json 文件。
    """

    def __init__(self, base_dir: str = ".json_vectors"):
        self._base = Path(base_dir)

    def _collection_path(self, name: str) -> str:
        return str(self._base / name / "index.json")

    def get_or_create_collection(
        self, name: str, metric: str = "cosine"
    ) -> JSONVectorCollection:
        return JSONVectorCollection(
            file_path=self._collection_path(name),
            name=name, metric=metric,
        )

    def delete_collection(self, name: str) -> None:
        import shutil
        col_dir = self._base / name
        if col_dir.exists():
            shutil.rmtree(col_dir)

    def list_collections(self) -> list[str]:
        if not self._base.exists():
            return []
        return [d.name for d in self._base.iterdir()
                if d.is_dir() and (d / "index.json").exists()]
