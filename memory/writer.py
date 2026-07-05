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
        self._evaluator_llm_call: Callable[[str], str] | None = None

    def set_llm(self, llm_callable: Callable[[str], str]) -> None:
        """注入 LLM 调用函数。llm_callable(prompt: str) -> str"""
        self._llm_call = llm_callable

    def set_evaluator_llm(self, llm_callable: Callable[[str], str]) -> None:
        """注入 Evaluator 专用 LLM 调用函数（可选，不设则复用 _llm_call）。"""
        self._evaluator_llm_call = llm_callable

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

    def _parse_cot_output(self, raw: str) -> list[dict]:
        """Extract JSON array from CoT response. Handles both <output> tags and raw JSON."""
        import json as _json

        # Try <output> tag first
        if "<output>" in raw and "</output>" in raw:
            start = raw.index("<output>") + len("<output>")
            end = raw.index("</output>")
            raw = raw[start:end].strip()

        if raw.startswith("```"):
            raw = raw.split("\n", 1)[1]
            if raw.endswith("```"):
                raw = raw[:-3]
        raw = raw.strip()

        return _json.loads(raw)

    def _evaluator_filter(self, items: list[dict]) -> list[dict]:
        """Second LLM pass: filter low-quality memories. Returns intersection."""
        import json as _json

        from prompt.memory_prompts import EVALUATOR_SYSTEM_PROMPT

        evaluator_llm = self._evaluator_llm_call or self._llm_call
        if not items or not evaluator_llm:
            return items

        payload = _json.dumps(items, ensure_ascii=False, indent=2)
        prompt = EVALUATOR_SYSTEM_PROMPT + "\n\n" + payload

        try:
            raw = evaluator_llm(prompt).strip()
            parsed = self._parse_cot_output(raw)
        except Exception:
            return items

        if not isinstance(parsed, dict):
            return items

        pass_names = set(parsed.get("pass", []))
        rejected = parsed.get("reject", [])
        if rejected:
            from common.log import logger
            logger.debug(
                f"[MemoryWriter] Evaluator 筛掉 {len(rejected)} 条: "
                + ", ".join(r.get("name", "?") for r in rejected)
            )

        return [it for it in items if it.get("name") in pass_names]

    def _vector_dedup(self, item: ExtractedItem) -> bool:
        """Check if a near-duplicate exists in the same category's Chroma collection.

        Returns True if duplicate found (should be skipped), False otherwise.
        """
        type_str = item.type.value
        collection = self.collections.get(type_str)
        if collection is None:
            return False

        try:
            emb = self.embedder.encode_single(item.body)
            result = collection.query(emb, n_results=self.config.vector_dedup_top_k)
        except Exception:
            return False

        ids = result.ids or []
        if not ids:
            return False

        distances = result.distances or []
        for dist in distances:
            similarity = 1.0 - dist
            if similarity >= self.config.vector_dedup_similarity_threshold:
                return True

        return False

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

            # 3. 向量去重
            if self.config.use_vector_dedup and self._vector_dedup(item):
                result.skipped_duplicate += 1
                continue

            # 4. slug 冲突 → 追加序号
            slug = self._resolve_slug(item)

            # 5. 写 .md 文件
            now = datetime.now()
            time_str = f"{now.year}年{now.month}月{now.day}号"
            timestamp = time.time()
            file_path = write_memory_file(
                type_str, slug, item.description, item.body,
                time_str=time_str, timestamp=timestamp,
            )

            # 6. 生成 embedding
            embedding = self.embedder.encode_single(item.body)

            # 7. 写入向量库（id 线程安全）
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

            # 8. 更新 MEMORY.md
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
        支持 CoT 推理链、Evaluator 二次校验、向量去重（通过 config 开关控制）。
        """
        import json as _json

        from prompt.memory_prompts import (
            EXTRACTION_SYSTEM_PROMPT, COT_EXTRACTION_SYSTEM_PROMPT,
            EXTRACTION_USER_TEMPLATE,
        )

        if not self._llm_call:
            return WriteResult()

        # ── 1. Build prompt (CoT or original) ──
        if self.config.use_cot_extraction:
            steps_text = "\n".join(
                f"{i+1}. {step}" for i, step in enumerate(self.config.cot_steps)
            )
            system = COT_EXTRACTION_SYSTEM_PROMPT.format(reasoning_steps=steps_text)
        else:
            system = EXTRACTION_SYSTEM_PROMPT

        try:
            dialogue = _json.dumps(messages, ensure_ascii=False, indent=2)
            user_prompt = EXTRACTION_USER_TEMPLATE.format(
                existing_memories=existing_memories,
                messages=dialogue,
            )
            full = system + "\n\n" + user_prompt
            raw = self._llm_call(full).strip()
        except Exception:
            return WriteResult()

        # ── 2. Parse raw items from LLM response ──
        try:
            raw_items = self._parse_cot_output(raw)
        except Exception:
            return WriteResult()

        # ── 3. Evaluator filter (if enabled) ──
        if self.config.use_evaluator and raw_items:
            raw_items = self._evaluator_filter(raw_items)

        # ── 4. Convert to ExtractedItem list ──
        extracted = []
        for item in raw_items:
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

        if not extracted:
            return WriteResult()

        # ── 5. Write (MD5 dedup + vector dedup + file write inside _write_unsafe) ──
        return self.write(extracted)
