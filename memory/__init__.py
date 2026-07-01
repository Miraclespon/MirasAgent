"""长期记忆模块 — 四类隔离的向量记忆系统。"""

from __future__ import annotations

from dataclasses import dataclass

from type.memory_types import (
    MemoryType, MemoryCandidate, ExtractedItem, WriteResult,
    EvictResult, DistillResult,
)
from memory.config import MemoryConfig
from memory.store import (
    write_memory_file, read_memory_index, read_memory_file,
    read_memory_frontmatter, list_memory_files, delete_memory_file,
    update_memory_index,
)
from memory.writer import MemoryWriter
from memory.retriever import MemoryRetriever
from memory.scorer import MemoryScorer
from memory.lifecycle import MemoryLifecycle
from memory.distiller import MemoryDistiller
from memory.lock import RWLock


@dataclass
class MemorySystem:
    """初始化后的记忆系统所有组件。"""
    writer: MemoryWriter
    retriever: MemoryRetriever
    lifecycle: MemoryLifecycle
    distiller: MemoryDistiller


def init_memory(config: MemoryConfig | None = None) -> MemorySystem:
    """初始化记忆系统：创建向量库、Writer、Retriever、Lifecycle、Distiller。"""
    import os

    from config import client, MODEL
    from vector_store.chroma_store import ChromaVectorStore
    from model.embedders import RemoteEmbedder
    from config import EMBED_API_URL, EMBED_API_KEY, EMBED_MODEL_NAME, EMBED_API_FORMAT

    def _llm_call(prompt: str) -> str:
        resp = client.messages.create(
            model=MODEL, max_tokens=4096,
            messages=[{"role": "user", "content": prompt}],
        )
        for block in resp.content:
            if block.type == "text":
                return block.text
        return ""

    config = config or MemoryConfig()
    memory_path = (
        os.path.expanduser(config.memory_dir)
        if config.memory_dir.startswith("~")
        else config.memory_dir
    )
    vector_store = ChromaVectorStore(
        persist_dir=os.path.join(memory_path, ".chroma"),
    )

    collections = {}
    for mt in ["user", "feedback", "project", "reference"]:
        collections[mt] = vector_store.get_or_create_collection(f"memory_{mt}")

    memory_embedder = RemoteEmbedder(
        EMBED_API_URL, EMBED_API_KEY, EMBED_MODEL_NAME,
        api_format=EMBED_API_FORMAT,
    )

    rwlock = RWLock()
    scorer = MemoryScorer(config)
    writer = MemoryWriter(collections, memory_embedder, rwlock, config)
    writer.set_llm(_llm_call)
    retriever = MemoryRetriever(collections, memory_embedder, rwlock, scorer, config)
    distiller = MemoryDistiller(rwlock, config)
    distiller.set_llm(_llm_call)
    lifecycle = MemoryLifecycle(collections, rwlock, config)

    return MemorySystem(
        writer=writer, retriever=retriever,
        lifecycle=lifecycle, distiller=distiller,
    )


import time as _time

_last_evict_time: float = 0.0
_EVICT_INTERVAL: float = 300.0  # 两次淘汰间隔 5 分钟


def maintain(
    lifecycle: MemoryLifecycle | None = None,
    distiller: MemoryDistiller | None = None,
):
    """运行记忆维护：淘汰（节流）+ 蒸馏检测。

    淘汰每 5 分钟最多跑一次。蒸馏有运行中标记，不重复启动。
    失败不影响主流程。
    """
    global _last_evict_time

    try:
        if lifecycle is not None and _time.monotonic() - _last_evict_time >= _EVICT_INTERVAL:
            lifecycle.check_and_evict()
            _last_evict_time = _time.monotonic()
    except Exception:
        pass

    try:
        if (distiller is not None
                and not distiller.is_distilling
                and distiller.should_distill()):
            distiller.distill_async()
    except Exception:
        pass


