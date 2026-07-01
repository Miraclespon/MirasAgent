"""向量存储抽象基类 — 定义 VectorStore / VectorCollection 接口。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
# Chroma 兼容 + JSON 可序列化的 metadata 值类型
MetaValue = str | int | float | bool
Metadata = dict[str, MetaValue]


@dataclass
class QueryResult:
    """向量查询结果，统一包装 Chroma / JSON 等后端的返回格式。"""
    ids: list[str]
    documents: list[str] | None = None
    metadatas: list[Metadata] | None = None
    embeddings: list[list[float]] | None = None
    distances: list[float] | None = None


class VectorCollection(ABC):
    """单个向量集合的操作接口。每个 collection 内有独立的向量空间。"""

    @property
    @abstractmethod
    def name(self) -> str: ...

    @property
    @abstractmethod
    def metric(self) -> str: ...

    @abstractmethod
    def add(
        self,
        ids: list[str],
        embeddings: list[list[float]],
        documents: list[str],
        metadatas: list[Metadata] | None = None,
    ) -> None:
        """批量添加向量条目。ids / embeddings / documents 长度必须一致。"""
        ...

    @abstractmethod
    def query(
        self,
        query_embedding: list[float],
        n_results: int = 10,
        where: Metadata | None = None,
    ) -> QueryResult:
        """按指定距离度量检索 top-n。where 为 metadata 过滤条件（Chroma 兼容语法）。"""
        ...

    @abstractmethod
    def get(self, where: Metadata | None = None) -> QueryResult:
        """获取集合中匹配条件的全部条目，不传 where 则获取所有。"""
        ...

    @abstractmethod
    def update(
        self,
        ids: list[str],
        metadatas: list[Metadata] | None = None,
        documents: list[str] | None = None,
    ) -> None:
        """更新指定条目的 metadata 和/或 document。"""
        ...

    @abstractmethod
    def delete(self, ids: list[str]) -> None:
        """按 id 列表删除条目。"""
        ...

    @abstractmethod
    def count(self, where: Metadata | None = None) -> int:
        """返回集合中匹配条件的条目数。"""
        ...


class VectorStore(ABC):
    """向量存储实例，管理多个 VectorCollection 的生命周期。"""

    @abstractmethod
    def get_or_create_collection(
        self, name: str, metric: str = "cosine"
    ) -> VectorCollection:
        """获取或创建指定名称的 collection。metric 可选 cosine / euclidean。"""
        ...

    @abstractmethod
    def delete_collection(self, name: str) -> None:
        """删除指定 collection。"""
        ...

    @abstractmethod
    def list_collections(self) -> list[str]:
        """列出所有 collection 名称。"""
        ...
