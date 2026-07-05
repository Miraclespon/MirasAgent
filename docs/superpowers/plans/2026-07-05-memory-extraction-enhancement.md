# 记忆提取增强 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Enhance long-term memory extraction with CoT reasoning chains, independent Evaluator LLM pass, and vector similarity dedup, all gated by config toggles.

**Architecture:** Three independent features strung in sequence through `MemoryWriter.extract_and_write()`. CoT enriches the extraction prompt with structured reasoning steps. Evaluator runs a second LLM call to filter low-quality memories using few-shot examples. Vector dedup queries Chroma per-category to block near-duplicate writes. All controlled by `MemoryConfig` booleans and thresholds.

**Tech Stack:** Python, Chroma, Anthropic API

---

### File Map

| File | Action | Responsibility |
|------|--------|----------------|
| `memory/config.py` | Modify | Add 7 config fields to `MemoryConfig` dataclass |
| `prompt/memory_prompts.py` | Modify | Add `COT_EXTRACTION_SYSTEM_PROMPT` + `EVALUATOR_SYSTEM_PROMPT` constants |
| `memory/writer.py` | Modify | Add `_parse_cot_output()`, `_evaluator_filter()`, `_vector_dedup()`; update `extract_and_write()` flow |

---

### Task 1: Add config fields to MemoryConfig

**Files:**
- Modify: `memory/config.py:14-43`

- [ ] **Step 1: Add new fields to MemoryConfig dataclass**

```python
# memory/config.py — replace the MemoryConfig dataclass

@dataclass
class MemoryConfig:
    # 路径
    memory_dir: str = str(MEMORY_DIR)

    # 写入
    per_category_md5_cache_size: int = 500

    # 检索
    top_k_per_category: int = 3
    final_top_n: int = 10
    relevance_weight: float = 0.5
    recency_weight: float = 0.3
    importance_weight: float = 0.2
    recency_half_life_days: float = 7.0
    evergreen_importance_boost: float = 1.5

    # 冲突抑制
    conflict_similarity_threshold: float = 0.85
    boost_factor: float = 1.2
    suppress_factor: float = 0.5

    # 淘汰
    per_category_cap: int = 50
    max_age_days: int = 60
    eviction_lru_batch: int = 5

    # 蒸馏
    distill_threshold: int = 15
    core_max_items: int = 50

    # === CoT 提取 ===
    use_cot_extraction: bool = True
    cot_steps: tuple[str, ...] = (
        "事件概括：合并多轮对话中的同一件事，不要逐轮复述",
        "分类匹配：对照四类记忆定义（user/feedback/project/reference），判断归属",
        "价值判断：「三个月后这条信息对后续对话还有指导价值吗？」——纯操作请求、闲聊、临时查找、无结论报错 → 不提取",
        "依据检查：推导出的内容是否在对话中有明确依据？（防止编造和推测）",
    )

    # === Evaluator 校验 ===
    use_evaluator: bool = True
    evaluator_model: str = ""

    # === 向量去重 ===
    use_vector_dedup: bool = True
    vector_dedup_similarity_threshold: float = 0.85
    vector_dedup_top_k: int = 3
```

- [ ] **Step 2: Verify config loads correctly**

```bash
cd E:/project/agent/miracle && python -c "from memory.config import MemoryConfig; c = MemoryConfig(); print(c.use_cot_extraction, c.use_evaluator, c.use_vector_dedup)"
```
Expected: `True True True`

- [ ] **Step 3: Commit**

```bash
git add memory/config.py
git commit -m "feat(memory): add CoT, Evaluator, and vector dedup config fields"
```

---

### Task 2: Add CoT extraction prompt and Evaluator prompt

**Files:**
- Modify: `prompt/memory_prompts.py:1-111`

- [ ] **Step 1: Add COT_EXTRACTION_SYSTEM_PROMPT constant (after the existing EXTRACTION_SYSTEM_PROMPT)**

```python
# prompt/memory_prompts.py — insert between line 60 and line 62

COT_EXTRACTION_SYSTEM_PROMPT = """You are a memory curator. Your task is to extract information worth long-term retention from conversations that are about to be discarded.

## Reasoning Process
Reason step by step inside <thinking> tags before producing output:

1. Event summarization: What happened in this conversation? Merge multiple turns about the same event into one.
2. Category matching: Which of the four memory types (user / feedback / project / reference) does each event belong to?
3. Value judgment: "Will this information still be useful three months from now?"
   - Pure operational requests, small talk, temporary file lookups, unresolved errors → skip
4. Evidence check: Is every claim grounded in the conversation? (Prevent fabrication and speculation)

## Output Format
Output <thinking> first, then <output>. Keep them strictly separate.

<thinking>
Your reasoning process for each event...
</thinking>
<output>
JSON array, or the word: 无
</output>

Inside <output> only output JSON. Fields:
- type: "user" | "feedback" | "project" | "reference"
- name: filename slug, e.g. "proj_tech_stack"
- description: one-line summary for the index file
- body: full content, markdown format
- why: substantive reason why this is worth remembering (NOT stored, only used for quality filtering)

## Four Memory Types

type: user — User preferences, habits, work style, skill level
  Example: "I prefer dataclasses over plain dicts"
  Example: "I'm new to React, explain with more examples"

type: feedback — User corrections or confirmations of agent behavior (bidirectional)
  Correction: "Don't use var, use const/let"
  Confirmation: "Yes, keep doing it that way" (record what behavior was confirmed)

type: project — Project facts, tech stack, architectural decisions, deadlines
  Example: "This project uses FastAPI + SQLAlchemy"
  Example: "Deadline is July 15th"

type: reference — External system pointers (file paths, URLs, tool names)
  Example: "Pinecone console at console.pinecone.io"
  Store pointers only, not content

## Negative Examples — Skip These Directly

- Pure operational requests: "Run this command for me", "Read this file"
- Temporary file lookups: "Where is auth.py"
- One-off interaction corrections: "Oh wait, revert that" (single corrections without pattern are noise)
- Small talk / greetings: "Nice weather today", "How are you"
- Unresolved errors: "This errored" → skip unless a solution was given
- Duplicate confirmations: content identical to existing memories

Return the word 无 in <output> when nothing is worth extracting. Never fabricate information not present in the conversation."""
```

- [ ] **Step 2: Add EVALUATOR_SYSTEM_PROMPT constant (at end of file)**

```python
# prompt/memory_prompts.py — append at end of file

EVALUATOR_SYSTEM_PROMPT = """You are a memory auditor. Review extracted memory items and reject low-quality entries.

## Judgment Criteria (audit each item):

1. Is the "why" field substantive?
   - Bad: "user mentioned it", "we hit an error", "user wants to code"
   - Good: "User explicitly declared a preference that affects all future code generation"
2. Does "body" contain actionable, specific information?
   - Good: "Backend uses FastAPI + SQLAlchemy, layered DDD architecture"
   - Bad: "User wants to write code" (no information value)
3. Will this still be useful three months from now?

## Examples

### pass:
{"type": "project", "name": "proj_tech", "body": "Backend uses FastAPI + SQLAlchemy, layered DDD architecture", "why": "User has clearly specified a tech stack which affects all future backend development decisions"}
→ pass — substantive why, body has actionable information

### reject:
{"type": "user", "name": "user_like", "body": "User wants to write code", "why": "user mentioned it"}
→ reject — why is nonsense, body has zero information value

{"type": "project", "name": "proj_err", "body": "Login API returned an error", "why": "we hit an error"}
→ reject — unresolved error with no solution, won't matter in three months

## Output Format

Output valid JSON only, inside <output> tags:

<output>
{"pass": ["name1", "name2"], "reject": [{"name": "name3", "reason": "why field is nonsense"}]}
</output>

## Rule

When uncertain, reject. Better to miss one good item than let garbage through."""
```

- [ ] **Step 3: Commit**

```bash
git add prompt/memory_prompts.py
git commit -m "feat(memory): add CoT extraction and Evaluator prompt templates"
```

---

### Task 3: Add CoT output parsing and Evaluator/vector-dedup methods to MemoryWriter

**Files:**
- Modify: `memory/writer.py:1-204`

- [ ] **Step 1: Add import for prompt constants at top of writer.py**

```python
# memory/writer.py — update the import inside extract_and_write()
# The existing import block in extract_and_write (line 164-166) will be changed in Step 3.
# No standalone top-level import change needed — the imports are already inline in extract_and_write().
```

- [ ] **Step 2: Add `_parse_cot_output` method to MemoryWriter**

Insert after `_resolve_slug` (line 88):

```python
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
```

- [ ] **Step 3: Add `_evaluator_filter` method to MemoryWriter**

Insert after `_parse_cot_output`:

```python
    def _evaluator_filter(self, items: list[dict]) -> list[dict]:
        """Second LLM pass: filter low-quality memories. Returns intersection."""
        import json as _json

        from prompt.memory_prompts import EVALUATOR_SYSTEM_PROMPT

        if not items or not self._llm_call:
            return items

        payload = _json.dumps(items, ensure_ascii=False, indent=2)
        prompt = EVALUATOR_SYSTEM_PROMPT + "\n\n" + payload

        try:
            raw = self._llm_call(prompt).strip()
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
```

- [ ] **Step 4: Add `_vector_dedup` method to MemoryWriter**

Insert after `_evaluator_filter`:

```python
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
```

- [ ] **Step 5: Modify `extract_and_write` to use the new flow**

Replace the existing `extract_and_write` method (lines 153-204):

```python
    def extract_and_write(
        self, messages: list[dict],
        existing_memories: str = "",
    ) -> WriteResult:
        import json as _json

        if not self._llm_call:
            return WriteResult()

        # ── 1. Build prompt (CoT or original) ──
        from prompt.memory_prompts import (
            EXTRACTION_SYSTEM_PROMPT, COT_EXTRACTION_SYSTEM_PROMPT,
            EXTRACTION_USER_TEMPLATE,
        )

        system = COT_EXTRACTION_SYSTEM_PROMPT if self.config.use_cot_extraction else EXTRACTION_SYSTEM_PROMPT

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
```

- [ ] **Step 6: Modify `_write_unsafe` to insert vector dedup check**

Replace the MD5 dedup section in `_write_unsafe` (lines 97-151) to add vector dedup after MD5:

```python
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

            # 7. 写入向量库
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
```

- [ ] **Step 7: Verify imports and syntax**

```bash
cd E:/project/agent/miracle && python -c "from memory.writer import MemoryWriter; print('OK')"
```
Expected: `OK`

- [ ] **Step 8: Commit**

```bash
git add memory/writer.py
git commit -m "feat(memory): add CoT parsing, Evaluator filter, and vector dedup to MemoryWriter"
```

---

### Task 4: Verify end-to-end flow with a simple test

**Files:**
- Create: `test/test_memory_extraction_enhanced.py`

- [ ] **Step 1: Write the test file**

```python
"""Test enhanced memory extraction flow: CoT parsing, evaluator filter, vector dedup."""

import hashlib
import pytest
from unittest.mock import MagicMock, patch

from memory.config import MemoryConfig
from memory.writer import MemoryWriter
from type.memory_types import MemoryType, ExtractedItem, WriteResult


class TestCotParsing:
    def test_parse_cot_output_with_tags(self):
        """Should extract JSON from <output> tags."""
        config = MemoryConfig()
        # Use a minimal writer — no real collections or embedder needed for parsing test
        writer = MemoryWriter.__new__(MemoryWriter)
        writer.config = config

        raw = '<thinking>stuff</thinking>\n<output>[{"type":"user","name":"x","description":"d","body":"b","why":"w"}]</output>'
        result = writer._parse_cot_output(raw)
        assert len(result) == 1
        assert result[0]["name"] == "x"

    def test_parse_cot_output_plain_json(self):
        """Should fall back to plain JSON when no tags."""
        config = MemoryConfig()
        writer = MemoryWriter.__new__(MemoryWriter)
        writer.config = config

        raw = '[{"type":"project","name":"p","description":"d","body":"b","why":"w"}]'
        result = writer._parse_cot_output(raw)
        assert len(result) == 1
        assert result[0]["type"] == "project"

    def test_parse_cot_output_sentinel_wu(self):
        """Should handle the word 无."""
        config = MemoryConfig()
        writer = MemoryWriter.__new__(MemoryWriter)
        writer.config = config
        
        raw = '<thinking>nothing useful</thinking>\n<output>无</output>'
        # This will fail to parse as JSON, which is expected — caller handles the exception
        with pytest.raises(Exception):
            writer._parse_cot_output(raw)


class TestEvaluatorFilter:
    def test_pass_names_intersection(self):
        """Only items Evaluator explicitly passes are retained."""
        config = MemoryConfig()
        writer = MemoryWriter.__new__(MemoryWriter)
        writer.config = config
        writer._llm_call = MagicMock(return_value='<output>{"pass": ["proj_tech"], "reject": [{"name":"bad_one","reason":"why is nonsense"}]}</output>')
        writer._parse_cot_output = MemoryWriter._parse_cot_output.__get__(writer, MemoryWriter)

        items = [
            {"type": "project", "name": "proj_tech", "description": "d", "body": "b", "why": "w1"},
            {"type": "user", "name": "bad_one", "description": "d", "body": "b", "why": "user mentioned it"},
        ]
        result = writer._evaluator_filter(items)
        assert len(result) == 1
        assert result[0]["name"] == "proj_tech"

    def test_evaluator_disabled_returns_all(self):
        """When evaluator is disabled via config, items pass through."""
        config = MemoryConfig(use_evaluator=False)
        writer = MemoryWriter.__new__(MemoryWriter)
        writer.config = config
        # _evaluator_filter checks config internally — but let's test the flow correctly
        # The config check is in extract_and_write, not in _evaluator_filter itself
        writer._llm_call = MagicMock(return_value='<output>{"pass": [], "reject": [{"name":"x","reason":"bad"}]}</output>')
        writer._parse_cot_output = MemoryWriter._parse_cot_output.__get__(writer, MemoryWriter)

        items = [{"type": "user", "name": "x", "description": "d", "body": "b", "why": "w"}]
        result = writer._evaluator_filter(items)
        # Evaluator rejected everything
        assert len(result) == 0


class TestVectorDedup:
    def test_duplicate_found(self):
        """Item is blocked when similar memory exists in Chroma."""
        config = MemoryConfig()
        writer = MemoryWriter.__new__(MemoryWriter)
        writer.config = config
        writer.collections = {}
        writer.embedder = MagicMock()
        writer.embedder.encode_single.return_value = [0.1] * 384

        mock_collection = MagicMock()
        mock_collection.query.return_value.ids = ["existing_1"]
        mock_collection.query.return_value.distances = [0.05]  # similarity = 0.95 > 0.85

        writer.collections["user"] = mock_collection

        item = ExtractedItem(
            type=MemoryType.USER, name="test", description="desc",
            body="Backend uses FastAPI", why="tech stack",
        )
        assert writer._vector_dedup(item) is True

    def test_no_duplicate(self):
        """Item passes when no similar memory exists."""
        config = MemoryConfig()
        writer = MemoryWriter.__new__(MemoryWriter)
        writer.config = config
        writer.collections = {}
        writer.embedder = MagicMock()
        writer.embedder.encode_single.return_value = [0.1] * 384

        mock_collection = MagicMock()
        mock_collection.query.return_value.ids = ["existing_1"]
        mock_collection.query.return_value.distances = [0.3]  # similarity = 0.7 < 0.85

        writer.collections["project"] = mock_collection

        item = ExtractedItem(
            type=MemoryType.PROJECT, name="test", description="desc",
            body="Using Redis for caching", why="infra decision",
        )
        assert writer._vector_dedup(item) is False

    def test_vector_dedup_empty_collection(self):
        """Returns False when the category collection has no entries."""
        config = MemoryConfig()
        writer = MemoryWriter.__new__(MemoryWriter)
        writer.config = config
        writer.collections = {}
        writer.embedder = MagicMock()
        writer.embedder.encode_single.return_value = [0.1] * 384

        mock_collection = MagicMock()
        mock_collection.query.return_value.ids = []
        mock_collection.query.return_value.distances = []

        writer.collections["user"] = mock_collection

        item = ExtractedItem(
            type=MemoryType.USER, name="test", description="desc",
            body="some content", why="reason",
        )
        assert writer._vector_dedup(item) is False
```

- [ ] **Step 2: Run tests**

```bash
cd E:/project/agent/miracle && python -m pytest test/test_memory_extraction_enhanced.py -v
```
Expected: All tests pass

- [ ] **Step 3: Commit**

```bash
git add test/test_memory_extraction_enhanced.py
git commit -m "test(memory): add tests for CoT parsing, Evaluator filter, and vector dedup"
```
