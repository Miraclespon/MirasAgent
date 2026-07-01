"""向量数据库抽象层 — 为 skill、memory 等模块提供统一的向量存储接口。"""

from vector_store.base import VectorStore, VectorCollection, QueryResult, MetaValue, Metadata

__all__ = ["VectorStore", "VectorCollection", "QueryResult", "MetaValue", "Metadata"]
