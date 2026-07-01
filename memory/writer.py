"""记忆写入管道 — 过滤 → 去重 → 写文件 → embed → 向量库。"""

from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Callable
from datetime import datetime

from vector_store.base import VectorCollection, Metadata
from model.embedders import BaseEmbedder

from memory.store import (
    write_memory_file, update_memory_index,
)
from memory.config import MemoryConfig
from memory.lock import RWLock
from type.memory_types import MemoryType, ExtractedItem, WriteResult


class MemoryWriter:
    """将 LLM 提取结果写入 .md 文件 + 向量库的管道。

    流程：丢 why → 哨兵过滤 → MD5去重 → slug 冲突检查
         → 写 .md → embed → 向量库 add → 更新索引

    写操作全程持写锁，确保写入期间无并发读写。
    """

    SENTINEL_VALUES = {"无", "None", "[]", "", " ", "null", "NULL", "空"}

    def __init__(
        self,
        collections: dict[str, VectorCollection],
        embedder: BaseEmbedder,
        rwlock: RWLock,
        config: MemoryConfig | None = None,
    ):
        self.collections = collections
        self.embedder = embedder
        self.rwlock = rwlock
        self.config = config or MemoryConfig()
        self._id_counter: int = 0
        self._id_lock = threading.Lock()
        self._cache_lock = threading.Lock()
        self._md5_cache: dict[str, set[str]] = {}
        self._llm_call: Callable[[str], str] | None = None

    def set_llm(self, llm_callable: Callable[[str], str]) -> None:
        """注入 LLM 调用函数。llm_callable(prompt: str) -> str"""
        self._llm_call = llm_callable

    def _next_id(self) -> str:
        with self._id_lock:
            self._id_counter += 1
            return str(self._id_counter)

    def _is_sentinel(self, item: ExtractedItem) -> bool:
        if not item.body or not item.body.strip():
            return True
        if item.body.strip() in self.SENTINEL_VALUES:
            return True
        return False

    def _is_duplicate(self, item: ExtractedItem) -> bool:
        content_hash = hashlib.md5(item.body.encode()).hexdigest()[:12]
        type_key = item.type.value
        with self._cache_lock:
            cache = self._md5_cache.setdefault(type_key, set())
            if content_hash in cache:
                return True
            if len(cache) >= self.config.per_category_md5_cache_size:
                cache.clear()
            cache.add(content_hash)
        return False

    def _resolve_slug(self, item: ExtractedItem) -> str:
        from memory.store import list_memory_files
        existing = list_memory_files(item.type.value)
        existing_names = {p.stem for p in existing}
        slug = f"{item.type.value}_{item.name}"
        if slug not in existing_names:
            return slug
        n = 2
        while f"{slug}_{n}" in existing_names:
            n += 1
        return f"{slug}_{n}"

    def write(self, items: list[ExtractedItem]) -> WriteResult:
        with self.rwlock.write_lock(timeout=30.0):
            return self._write_unsafe(items)

    def _write_unsafe(self, items: list[ExtractedItem]) -> WriteResult:
        result = WriteResult()

        for item in items:
            type_str = item.type.value

            # 1. 哨兵过滤
            if self._is_sentinel(item):
                result.skipped_sentinel += 1
                continue

            # 2. MD5 去重
            if self._is_duplicate(item):
                result.skipped_duplicate += 1
                continue

            # 3. slug 冲突 → 追加序号
            slug = self._resolve_slug(item)

            # 4. 写 .md 文件
            now = datetime.now()
            time_str = f"{now.year}年{now.month}月{now.day}号"
            timestamp = time.time()
            file_path = write_memory_file(
                type_str, slug, item.description, item.body,
                time_str=time_str, timestamp=timestamp,
            )

            # 5. 生成 embedding
            embedding = self.embedder.encode_single(item.body)

            # 6. 写入向量库（id 线程安全）
            vid = self._next_id()
            metadata: Metadata = {
                "name": item.name,
                "description": item.description,
                "type": type_str,
                "time": time_str,
                "timestamp": timestamp,
                "file_path": file_path,
            }
            if type_str in self.collections:
                self.collections[type_str].add(
                    ids=[vid], embeddings=[embedding],
                    documents=[item.body], metadatas=[metadata],
                )

            # 7. 更新 MEMORY.md
            update_memory_index(type_str, {
                "file": file_path,
                "description": item.description,
            })

            result.written += 1
            result.ids.append(vid)
            result.file_paths.append(file_path)

        return result

    def extract_and_write(
        self, messages: list[dict],
        existing_memories: str = "",
    ) -> WriteResult:
        """完整的 提取→写入 管道。

        对即将丢弃的消息调 LLM 做按事件提取，解析 JSON 后走 write() 管道写入。
        提取失败不影响主流程，返回空 WriteResult。
        """
        import json as _json

        from prompt.memory_prompts import (
            EXTRACTION_SYSTEM_PROMPT, EXTRACTION_USER_TEMPLATE,
        )

        if not self._llm_call:
            return WriteResult()

        try:
            dialogue = _json.dumps(messages, ensure_ascii=False, indent=2)
            prompt = EXTRACTION_USER_TEMPLATE.format(
                existing_memories=existing_memories,
                messages=dialogue,
            )
            full = EXTRACTION_SYSTEM_PROMPT + "\n\n" + prompt
            raw = self._llm_call(full).strip()

            if raw.startswith("```"):
                raw = raw.split("\n", 1)[1]
                if raw.endswith("```"):
                    raw = raw[:-3]
            raw = raw.strip()

            items = _json.loads(raw)
        except Exception:
            return WriteResult()

        extracted = []
        for item in items:
            try:
                mt = MemoryType(item["type"])
            except (KeyError, ValueError):
                continue
            extracted.append(ExtractedItem(
                type=mt,
                name=item.get("name", "unknown"),
                description=item.get("description", ""),
                body=item.get("body", item.get("description", "")),
                why=item.get("why", ""),
            ))

        return self.write(extracted) if extracted else WriteResult()
