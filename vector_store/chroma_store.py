"""Chroma 向量存储实现 — 封装 chromadb.PersistentClient。"""

from __future__ import annotations

from typing import TYPE_CHECKING

from vector_store.base import (
    VectorStore, VectorCollection, QueryResult, Metadata,
)

if TYPE_CHECKING:
    import chromadb


class ChromaVectorCollection(VectorCollection):
    """包装 chromadb Collection 的标准接口。"""

    def __init__(self, chroma_collection: "chromadb.Collection", name: str, metric: str = "cosine"):
        self._col = chroma_collection
        self._name = name
        self._metric = metric

    @property
    def name(self) -> str:
        return self._name

    @property
    def metric(self) -> str:
        return self._metric

    def add(
        self, ids: list[str], embeddings: list[list[float]],
        documents: list[str], metadatas: list[Metadata] | None = None,
    ) -> None:
        self._col.add(ids=ids, embeddings=embeddings,
                      documents=documents, metadatas=metadatas)

    def query(
        self, query_embedding: list[float], n_results: int = 10,
        where: Metadata | None = None,
    ) -> QueryResult:
        kwargs = {"query_embeddings": [query_embedding], "n_results": n_results}
        if where is not None:
            kwargs["where"] = where
        result = self._col.query(**kwargs)
        return QueryResult(
            ids=result.get("ids", [[]])[0] or [],
            documents=result.get("documents", [[]])[0],
            metadatas=result.get("metadatas", [[]])[0],
            embeddings=None,
            distances=result.get("distances", [[]])[0],
        )

    def get(self, where: Metadata | None = None) -> QueryResult:
        kwargs = {}
        if where is not None:
            kwargs["where"] = where
        result = self._col.get(**kwargs)
        return QueryResult(
            ids=result.get("ids") or [],
            documents=result.get("documents"),
            metadatas=result.get("metadatas"),
            embeddings=result.get("embeddings"),
            distances=None,
        )

    def update(
        self, ids: list[str], metadatas: list[Metadata] | None = None,
        documents: list[str] | None = None,
    ) -> None:
        kwargs = {"ids": ids}
        if metadatas is not None:
            kwargs["metadatas"] = metadatas
        if documents is not None:
            kwargs["documents"] = documents
        self._col.update(**kwargs)

    def delete(self, ids: list[str]) -> None:
        self._col.delete(ids=ids)

    def count(self, where: Metadata | None = None) -> int:
        kwargs = {}
        if where is not None:
            kwargs["where"] = where
        result = self._col.get(**kwargs)
        return len(result.get("ids") or [])


class ChromaVectorStore(VectorStore):
    """基于 chromadb.PersistentClient 的向量存储实例。

    persist_dir — Chroma 持久化目录路径
    """

    def __init__(self, persist_dir: str = ".chroma_index"):
        import chromadb
        from chromadb.config import Settings
        self._client = chromadb.PersistentClient(
            path=persist_dir,
            settings=Settings(anonymized_telemetry=False),
        )

    def get_or_create_collection(
        self, name: str, metric: str = "cosine"
    ) -> ChromaVectorCollection:
        chroma_col = self._client.get_or_create_collection(
            name=name,
            metadata={"hnsw:space": metric},
        )
        return ChromaVectorCollection(chroma_col, name=name, metric=metric)

    def delete_collection(self, name: str) -> None:
        try:
            self._client.delete_collection(name)
        except Exception:
            pass

    def list_collections(self) -> list[str]:
        return [c.name for c in self._client.list_collections()]
