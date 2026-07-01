"""记忆生命周期管理 — 容量上限 + 过期淘汰双轨机制。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from vector_store.base import VectorCollection
from memory.store import delete_memory_file
from memory.config import MemoryConfig
from memory.lock import RWLock


@dataclass
class EvictResult:
    """淘汰结果摘要。"""
    evicted_capacity: int = 0
    evicted_expired: int = 0
    details: list[str] = field(default_factory=list)


class MemoryLifecycle:
    """双轨淘汰：各类别独立计数、独立淘汰。

    轨道一：每类文件数 > per_category_cap → LRU 删除最老 N 条
    轨道二：age > max_age_days → 直接删除
    蒸馏到 core.md 的常青条目不受轨道二影响

    淘汰操作持写锁，确保删除期间无并发读写。
    """

    def __init__(
        self,
        collections: dict[str, VectorCollection],
        rwlock: RWLock,
        config: MemoryConfig | None = None,
    ):
        self.collections = collections
        self.rwlock = rwlock
        self.config = config or MemoryConfig()

    def check_and_evict(self) -> EvictResult:
        with self.rwlock.write_lock(timeout=30.0):
            return self._evict_unsafe()

    def _evict_unsafe(self) -> EvictResult:
        result = EvictResult()
        now = datetime.now()

        for mem_type, collection in self.collections.items():
            all_entries = collection.get()
            if not all_entries.ids:
                continue

            entries = []
            for i, eid in enumerate(all_entries.ids):
                meta = all_entries.metadatas[i] if all_entries.metadatas else {}
                ts = meta.get("timestamp", 0.0)
                entries.append((eid, ts, meta))

            entries.sort(key=lambda x: x[1])

            # 轨道二：过期淘汰
            expired_ids = []
            for eid, ts, meta in entries:
                age_days = (now.timestamp() - ts) / 86400.0 if ts else 0
                if age_days > self.config.max_age_days:
                    expired_ids.append(eid)

            if expired_ids:
                collection.delete(expired_ids)
                for eid in expired_ids:
                    fp = self._find_file_path(entries, eid)
                    if fp:
                        delete_memory_file(fp)
                result.evicted_expired += len(expired_ids)

            # 轨道一：容量淘汰
            remaining = collection.count()
            if remaining > self.config.per_category_cap:
                excess = remaining - self.config.per_category_cap
                to_evict = max(excess, self.config.eviction_lru_batch)
                still_entries = [
                    (eid, ts, meta) for eid, ts, meta in entries
                    if eid not in expired_ids
                ]
                for eid, ts, meta in still_entries[:to_evict]:
                    collection.delete([eid])
                    fp = meta.get("file_path", "")
                    if fp:
                        delete_memory_file(fp)
                result.evicted_capacity += min(to_evict, len(still_entries))

        return result

    def _find_file_path(self, entries: list[tuple], eid: str) -> str:
        for entry_id, _, meta in entries:
            if entry_id == eid:
                return meta.get("file_path", "")
        return ""
