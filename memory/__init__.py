"""长期记忆模块 — 四类隔离的向量记忆系统。"""

from memory.config import MemoryConfig, MemoryType
from memory.store import (
    write_memory_file, read_memory_index, read_memory_file,
    read_memory_frontmatter, list_memory_files, delete_memory_file,
    update_memory_index,
)
from memory.writer import MemoryWriter, ExtractedItem, WriteResult
from memory.retriever import MemoryRetriever
from memory.scorer import MemoryScorer, MemoryCandidate
from memory.lifecycle import MemoryLifecycle, EvictResult
from memory.distiller import MemoryDistiller, DistillResult
from memory.lock import RWLock

__all__ = [
    # Config
    "MemoryConfig", "MemoryType",
    # Store
    "write_memory_file", "read_memory_index", "read_memory_file",
    "read_memory_frontmatter", "list_memory_files", "delete_memory_file",
    "update_memory_index",
    # Writer
    "MemoryWriter", "ExtractedItem", "WriteResult",
    # Retriever
    "MemoryRetriever",
    # Scorer
    "MemoryScorer", "MemoryCandidate",
    # Lifecycle
    "MemoryLifecycle", "EvictResult",
    # Distiller
    "MemoryDistiller", "DistillResult",
    # Lock
    "RWLock",
]
