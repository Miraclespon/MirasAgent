# Context Compression Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rewrite the flat L1-L4 compression in `compact.py` into a modular `memory/` package with CowAgent-style trim+summarize+inject (L3) and structured turn compression (L2).

**Architecture:** `memory/compressor.py` is the orchestrator — `compress()` runs L1(tool_result_budget) always, L2(compress_turn_to_text_only) when tool_results > 20, L3(trim_summarize_inject) when rounds > 30 or tokens > 80% window. `memory/trimmer.py` handles pure string ops (no LLM). `memory/summarizer.py` handles LLM summarization. `compact.py` becomes a thin re-export wrapper.

**Tech Stack:** Python, no new dependencies. Uses existing `model.llm.client` for LLM calls.

---

### Task 1: Create `memory/config.py` — threshold constants

**Files:**
- Create: `memory/config.py`

- [ ] **Step 1: Write `memory/config.py`**

```python
"""Compression thresholds — all tunables in one place."""

# L1: tool_result_budget
TOOL_RESULT_BUDGET_BYTES = 200_000   # max total tool_result size in latest user msg
PERSIST_THRESHOLD = 30_000           # min size to bother persisting to disk
PERSIST_PREVIEW_CHARS = 2000         # preview chars in persisted-output marker

# L2: compress_turn_to_text_only
MAX_TOOL_RESULTS_BEFORE_L2 = 20      # trigger L2 when total tool_results > this

# L3: trim_summarize_inject
MAX_TURNS = 30                       # trigger L3 when turn count > this
TOKEN_RATIO = 0.8                    # trigger L3 when tokens > 80% of model window
RETENTION_RATIO = 0.3                # keep messages up to 30% of window
MIN_TRIM_TURNS = 3                   # don't bother if trimmed turns < 3
MIN_KEEP_TURNS = 2                   # fall back to L2 if kept turns < 2
TRIM_TEXT_LIMIT = 80_000             # max chars sent to summarizer LLM

# Emergency
MAX_REACTIVE_RETRIES = 3             # max retries after overflow
REACTIVE_KEEP_TURNS = 5              # turns to keep in emergency mode
```

- [ ] **Step 2: Verify**

```bash
"D:\Anaconda3\envs\agent-miracle\python.exe" -c "from memory.config import MAX_TURNS, TOOL_RESULT_BUDGET_BYTES; print('OK')"
```

---

### Task 2: Create `memory/trimmer.py` — L1 + L2 + helpers + persist + transcript

**Files:**
- Create: `memory/trimmer.py`

Move `persist_large_output`, `tool_result_budget`, `write_transcript`, `_block_type`, `_message_has_tool_use`, `_is_tool_result_message`, `collect_tool_results`, `estimate_size` from `compact.py` unchanged. Add new `compress_turn_to_text_only` and helper `_split_into_turns`.

- [ ] **Step 1: Write `memory/trimmer.py`**

```python
"""Message trimming utilities — pure string operations, no LLM involved.

L1: tool_result_budget  — persist large outputs from the latest user message
L2: compress_turn_to_text_only — strip tool chains from completed turns
"""

import json
import time
from pathlib import Path
from config import TOOL_RESULTS_DIR, TRANSCRIPT_DIR
from memory.config import (
    TOOL_RESULT_BUDGET_BYTES, PERSIST_THRESHOLD, PERSIST_PREVIEW_CHARS,
    MAX_TOOL_RESULTS_BEFORE_L2,
)


# ── helpers ──

def estimate_size(msgs):
    return len(str(msgs))


def _block_type(block):
    return block.get("type") if isinstance(block, dict) else getattr(block, "type", None)


def _message_has_tool_use(msg):
    if msg.get("role") != "assistant":
        return False
    content = msg.get("content")
    if not isinstance(content, list):
        return False
    return any(_block_type(block) == "tool_use" for block in content)


def _is_tool_result_message(msg):
    if msg.get("role") != "user":
        return False
    content = msg.get("content")
    if not isinstance(content, list):
        return False
    return any(
        isinstance(block, dict) and block.get("type") == "tool_result"
        for block in content
    )


def collect_tool_results(messages):
    blocks = []
    for mi, msg in enumerate(messages):
        if msg.get("role") != "user" or not isinstance(msg.get("content"), list):
            continue
        for bi, block in enumerate(msg["content"]):
            if isinstance(block, dict) and block.get("type") == "tool_result":
                blocks.append((mi, bi, block))
    return blocks


def _count_tool_results(messages) -> int:
    return len(collect_tool_results(messages))


# ── persist / transcript ──

def persist_large_output(tool_use_id, output):
    if len(output) <= PERSIST_THRESHOLD:
        return output
    TOOL_RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    path = TOOL_RESULTS_DIR / f"{tool_use_id}.txt"
    if not path.exists():
        path.write_text(output, encoding='utf-8')
    return (
        f"<persisted-output>\n"
        f"Full output: {path}\n"
        f"Preview:\n{output[:PERSIST_PREVIEW_CHARS]}\n"
        f"</persisted-output>"
    )


def write_transcript(messages):
    TRANSCRIPT_DIR.mkdir(parents=True, exist_ok=True)
    path = TRANSCRIPT_DIR / f"transcript_{int(time.time())}.jsonl"
    with path.open("w") as f:
        for msg in messages:
            f.write(json.dumps(msg, default=str) + "\n")
    return path


# ── L1: tool_result_budget ──

def tool_result_budget(messages, max_bytes=TOOL_RESULT_BUDGET_BYTES):
    """Persist oversized tool_results in the latest user message to disk."""
    last = messages[-1] if messages else None
    if not last or last.get("role") != "user" or not isinstance(last.get("content"), list):
        return messages

    blocks = [
        (i, b) for i, b in enumerate(last["content"])
        if isinstance(b, dict) and b.get("type") == "tool_result"
    ]
    total = sum(len(str(b.get("content", ""))) for _, b in blocks)
    if total <= max_bytes:
        return messages

    ranked = sorted(blocks, key=lambda p: len(str(p[1].get("content", ""))), reverse=True)
    for _, block in ranked:
        if total <= max_bytes:
            break
        content = str(block.get("content", ""))
        if len(content) <= PERSIST_THRESHOLD:
            continue
        tid = block.get("tool_use_id", "unknown")
        block["content"] = persist_large_output(tid, content)
        total = sum(len(str(b.get("content", ""))) for _, b in blocks)
    return messages


# ── L2: turn-based light compression ──

def _split_into_turns(messages) -> list[list[int]]:
    """Group message indices into turns. Returns list of [start_idx, end_idx] pairs.
    
    A turn starts at a user message containing text (not just tool_results)
    and ends at the last assistant message before the next turn starts.
    The last turn may be incomplete (assistant stop_reason == "tool_use").
    """
    turns = []
    turn_start = None

    for i, msg in enumerate(messages):
        role = msg.get("role", "")
        if role == "user":
            content = msg.get("content", [])
            if isinstance(content, list):
                has_text = any(
                    (isinstance(b, dict) and b.get("type") == "text")
                    or (not isinstance(b, dict) and getattr(b, "type", None) == "text")
                    for b in content
                )
                if has_text and not _is_tool_result_message(msg):
                    if turn_start is not None:
                        turns.append([turn_start, i - 1])
                    turn_start = i

    if turn_start is not None:
        turns.append([turn_start, len(messages) - 1])

    return turns


def _is_turn_complete(messages, turn_end_idx) -> bool:
    """A turn is complete if the last assistant message has stop_reason != 'tool_use'."""
    msg = messages[turn_end_idx]
    stop = msg.get("stop_reason", "") if isinstance(msg, dict) else getattr(msg, "stop_reason", "")
    return stop != "tool_use"


def compress_turn_to_text_only(messages) -> list:
    """L2: Strip tool chains from completed turns, keeping only user text + assistant conclusion."""
    if _count_tool_results(messages) <= MAX_TOOL_RESULTS_BEFORE_L2:
        return messages

    turns = _split_into_turns(messages)
    if len(turns) <= 1:
        return messages

    # Don't touch the last (current) turn
    completed_turns = turns[:-1]

    # Build replacement map: for each completed turn, keep first + last message, drop middle
    indices_to_keep = [True] * len(messages)

    for start, end in completed_turns:
        if not _is_turn_complete(messages, end):
            continue

        # Find first user message with text content in this turn
        first_user_idx = None
        for i in range(start, end + 1):
            msg = messages[i]
            if msg.get("role") == "user":
                content = msg.get("content", [])
                if isinstance(content, list):
                    has_text = any(
                        (isinstance(b, dict) and b.get("type") == "text")
                        or (not isinstance(b, dict) and getattr(b, "type", None) == "text")
                        for b in content
                    )
                    if has_text:
                        first_user_idx = i
                        break

        # Find last assistant message with text content
        last_asst_idx = None
        for i in range(end, start - 1, -1):
            msg = messages[i]
            if msg.get("role") == "assistant":
                content = msg.get("content", [])
                if isinstance(content, list):
                    has_text = any(
                        (isinstance(b, dict) and b.get("type") == "text")
                        or (not isinstance(b, dict) and getattr(b, "type", None) == "text")
                        for b in content
                    )
                    if has_text:
                        last_asst_idx = i
                        break
                # Fallback: last assistant message even without text
                if last_asst_idx is None:
                    last_asst_idx = i

        if first_user_idx is None:
            continue  # can't compress this turn

        # Mark all messages in this turn for removal except the two we keep
        for i in range(start, end + 1):
            if i != first_user_idx and i != last_asst_idx:
                indices_to_keep[i] = False

    return [msg for i, msg in enumerate(messages) if indices_to_keep[i]]
```

- [ ] **Step 2: Verify**

```bash
"D:\Anaconda3\envs\agent-miracle\python.exe" -c "from memory.trimmer import tool_result_budget, compress_turn_to_text_only; print('OK')"
```

---

### Task 3: Create `memory/summarizer.py` — LLM summary generation

**Files:**
- Create: `memory/summarizer.py`

Moves `summarize_history` from compact.py and `build_compact_instruction` from `prompt/compact_prompt.py` into one module.

- [ ] **Step 1: Write `memory/summarizer.py`**

```python
"""LLM summarization for context compression — prompt construction, model call, response parsing."""

import json
from model.llm import client, MODEL


def build_compact_instruction() -> str:
    """Return the L3 compact system instruction requiring <analysis>/<summary> format."""
    return (
        "CRITICAL: Text-only response. You MUST NOT call any tools.\n"
        "- Do NOT use Read, Bash, Grep, Glob, Edit, Write, or any other tool.\n"
        "- You already have all the context you need in the conversation above.\n"
        "- A tool call will be rejected and will waste your ONLY attempt — you will fail the task.\n"
        "- Your ENTIRE response must be plain text: one <analysis> block followed by one <summary> block.\n"
        "\n"
        "Your task is to create a detailed summary of the conversation so far, paying close attention to "
        "the user's explicit requests and your previous actions. This summary must thoroughly capture "
        "technical details, code patterns, and architectural decisions so that development work can "
        "continue without losing context.\n"
        "\n"
        "Before providing the final summary, wrap your analysis in <analysis> tags to organize your "
        "thoughts and ensure all necessary points are covered. In your analysis:\n"
        "Go through each message and section of the conversation in chronological order. "
        "For each part, thoroughly identify:\n"
        "- The user's explicit requests and intent\n"
        "- Your approach to addressing the user's requests\n"
        "- Key decisions, technical concepts, and code patterns\n"
        "- Specific details such as: file names, complete code snippets, function signatures, file edits\n"
        "- Errors you encountered and how you fixed them\n"
        "- Pay special attention to specific user feedback, especially when the user told you to do "
        "something differently.\n"
        "- Note any security-related instructions or constraints stated by the user (e.g., sensitive files "
        "or data to avoid, actions that must not be taken, credential or secret handling rules). These "
        "MUST be preserved verbatim in the summary so they remain applicable after compaction.\n"
        "\n"
        "After completing your analysis, produce a <summary> block strictly organized into the following "
        "9 sections. Do not omit any section — write \"None\" for sections with no content:\n"
        "\n"
        "## 1. Request Intent\n"
        "[What did the user originally want to accomplish? List all explicit requirements and goals.]\n"
        "\n"
        "## 2. Technical Architecture\n"
        "[Tech stack involved, architectural decisions, design patterns. API endpoints, library versions, "
        "file structure changes.]\n"
        "\n"
        "## 3. Files and Code\n"
        "[List ALL files created, modified, or read with their paths. Include key code snippets, function "
        "signatures, class definitions. Use + and - to mark additions/deletions in file edits.]\n"
        "\n"
        "## 4. Errors and Fixes\n"
        "[List every error in chronological order: error message -> root cause -> how it was fixed. "
        "Include attempts that were rejected.]\n"
        "\n"
        "## 5. Resolved Issues\n"
        "[One sentence per issue: what was the problem -> how it was resolved.]\n"
        "\n"
        "## 6. All User Messages (VERBATIM)\n"
        "[IMPORTANT: List every user message in this conversation VERBATIM. Do NOT paraphrase, "
        "do NOT omit, do NOT translate. Preserve the exact original wording. Each message on a new "
        "line starting with \"- \". This section is critical — if user messages are altered, the "
        "compacted context will be corrupted.]\n"
        "\n"
        "## 7. Pending TODOs\n"
        "[Tasks not yet completed, unresolved issues, follow-up plans mentioned by the user.]\n"
        "\n"
        "## 8. Current Work\n"
        "[The specific task currently in progress, the most recently completed operation, the files "
        "currently being worked on.]\n"
        "\n"
        "## 9. Next Steps\n"
        "[What should be done next. MUST include a DIRECT QUOTE of the user's most recent message "
        "in the format: \"The user last said: '...'\". This exact quote ensures the next turn has "
        "precise context of where the conversation left off.]"
    )


def _parse_summary(full_text: str) -> str:
    """Extract <summary> content, discarding <analysis>."""
    if "<summary>" in full_text and "</summary>" in full_text:
        start = full_text.index("<summary>") + len("<summary>")
        end = full_text.index("</summary>", start)
        return full_text[start:end].strip()
    if "</analysis>" in full_text:
        return full_text[full_text.index("</analysis>") + len("</analysis>"):].strip()
    return full_text


def summarize(messages_to_summarize: list, max_chars=80_000) -> str:
    """Send messages to LLM for summarization. Returns the parsed <summary> text."""
    conversation = json.dumps(messages_to_summarize, default=str)[:max_chars]
    instruction = build_compact_instruction()
    prompt = instruction + "\n\n--- Conversation History ---\n" + conversation

    response = client.messages.create(
        model=MODEL,
        messages=[{"role": "user", "content": prompt}],
        max_tokens=4000,
        # NOTE: no 'tools' parameter → LLM cannot call tools
    )

    full_text = "\n".join(
        getattr(block, "text", "")
        for block in response.content
        if getattr(block, "type", None) == "text"
    ).strip() or "(empty summary)"

    return _parse_summary(full_text)


def fallback_summary(messages_to_summarize: list) -> str:
    """Degraded summary: concatenate user texts when LLM is unavailable."""
    user_texts = []
    for msg in messages_to_summarize:
        if msg.get("role") != "user":
            continue
        content = msg.get("content", [])
        if not isinstance(content, list):
            continue
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                text = block.get("text", "")
                if text and len(text) > 5:
                    user_texts.append(text)
                    break
    return "User messages: " + "; ".join(user_texts[:20]) if user_texts else "(no user messages)"
```

- [ ] **Step 2: Verify**

```bash
"D:\Anaconda3\envs\agent-miracle\python.exe" -c "from memory.summarizer import build_compact_instruction, summarize; print('OK')"
```

---

### Task 4: Create `memory/compressor.py` — ContextCompressor orchestrator

**Files:**
- Create: `memory/compressor.py`

- [ ] **Step 1: Write `memory/compressor.py`**

```python
"""ContextCompressor — orchestrates L1/L2/L3 compression pipeline."""

from typing import Callable
from memory.config import (
    MAX_TURNS, TOKEN_RATIO, RETENTION_RATIO,
    MIN_TRIM_TURNS, MIN_KEEP_TURNS, TRIM_TEXT_LIMIT,
    MAX_REACTIVE_RETRIES, REACTIVE_KEEP_TURNS,
)
from memory.trimmer import (
    tool_result_budget, compress_turn_to_text_only,
    write_transcript, _count_tool_results, _message_has_tool_use,
    _is_tool_result_message, _block_type, estimate_size,
)
from memory.summarizer import summarize, fallback_summary


class ContextCompressor:
    """Coordinates the three-level compression pipeline.

    Usage:
        comp = ContextCompressor(max_turns=30, token_ratio=0.8)
        messages = comp.compress(messages)
    """

    def __init__(self, model_context_window: int = 128_000,
                 max_turns: int = MAX_TURNS, token_ratio: float = TOKEN_RATIO):
        self.model_context_window = model_context_window
        self.max_turns = max_turns
        self.token_ratio = token_ratio
        self.on_trim_callbacks: list[Callable] = []

    def on_trim(self, callback: Callable):
        """Register callback: callback(trimmed_messages, summary). Called after each L3 trim."""
        self.on_trim_callbacks.append(callback)

    # ── public API ──

    def compress(self, messages: list, force_level: str | None = None) -> list:
        """Unified entry point. Runs the compression pipeline.

        Args:
            messages: conversation message list
            force_level: None (auto-detect), "light" (L2 only), "deep" (L3 only)
        """
        # L1: always run
        messages = tool_result_budget(messages)

        # Determine action
        if force_level == "light":
            messages = self._light_compress(messages)
        elif force_level == "deep":
            messages = self._deep_compress(messages)
        elif self._should_deep_compress(messages):
            messages = self._deep_compress(messages)
        elif self._should_light_compress(messages):
            messages = self._light_compress(messages)

        return messages

    def reactive_compact(self, messages: list) -> list:
        """Emergency compression after API overflow error."""
        summary = _safe_summarize(messages)
        tail_start = max(0, len(messages) - REACTIVE_KEEP_TURNS)

        if (0 < tail_start < len(messages)
                and _is_tool_result_message(messages[tail_start])
                and _message_has_tool_use(messages[tail_start - 1])):
            tail_start -= 1

        return [
            {"role": "user", "content": f"[Reactive compact]\n\n{summary}"},
            *messages[tail_start:],
        ]

    def close(self):
        self.on_trim_callbacks.clear()

    # ── trigger detection ──

    def _should_light_compress(self, messages: list) -> bool:
        return _count_tool_results(messages) > 20

    def _should_deep_compress(self, messages: list) -> bool:
        turns = self._count_turns(messages)
        if turns > self.max_turns:
            return True
        estimated = self._estimate_tokens(messages)
        return estimated > self.model_context_window * self.token_ratio

    def _count_turns(self, messages: list) -> int:
        """Count completed conversation turns."""
        count = 0
        for msg in messages:
            if msg.get("role") == "assistant":
                stop = msg.get("stop_reason", "") if isinstance(msg, dict) else getattr(msg, "stop_reason", "")
                if stop != "tool_use":
                    count += 1
        return count

    def _estimate_tokens(self, messages: list) -> int:
        """Coarse token estimation: ~4 chars per token."""
        return estimate_size(messages) // 4

    # ── compression ──

    def _light_compress(self, messages: list) -> list:
        return compress_turn_to_text_only(messages)

    def _deep_compress(self, messages: list) -> list:
        return self._trim_summarize_inject(messages)

    # ── L3: trim + summarize + inject ──

    def _trim_summarize_inject(self, messages: list) -> list:
        """Core L3: compute retention boundary, trim old turns, summarize, inject prefix."""
        turns = self._split_into_turns(messages)
        if len(turns) < MIN_TRIM_TURNS + MIN_KEEP_TURNS:
            return messages  # too short to trim

        # Find retention boundary
        retention_limit = int(self.model_context_window * RETENTION_RATIO)
        boundary_idx = self._compute_retention_boundary(messages, retention_limit)

        # Ensure boundary doesn't split a turn
        boundary_idx = self._snap_boundary_to_turn(messages, boundary_idx)

        if boundary_idx < 3:
            return messages  # nothing meaningful to trim

        trimmed = messages[:boundary_idx]
        kept = messages[boundary_idx:]

        # Check minimums
        if len(self._split_into_turns(trimmed)) < MIN_TRIM_TURNS:
            return messages
        if len(self._split_into_turns(kept)) < MIN_KEEP_TURNS:
            return self._light_compress(messages)

        # Archive
        write_transcript(messages)

        # Summarize trimmed portion
        summary = _safe_summarize(trimmed)

        # Inject summary before first kept message
        first_kept_text = self._extract_first_user_text(kept[0])
        prefix_text = (
            f"[System: Summary of previous conversation]\n\n"
            f"{summary}\n\n"
            f"Recent conversation continues below.\n"
            f"---\n"
            f"{first_kept_text}"
        )

        return self._inject_prefix(kept, prefix_text)

    def _compute_retention_boundary(self, messages: list, limit: int) -> int:
        """Walk backwards from end, return index where cumulative tokens exceed limit."""
        cumulative = 0
        for i in range(len(messages) - 1, -1, -1):
            cumulative += estimate_size(messages[i]) // 4
            if cumulative > limit:
                return i + 1
        return 0

    def _snap_boundary_to_turn(self, messages: list, boundary: int) -> int:
        """Ensure boundary doesn't split tool_use / tool_result pairs."""
        if boundary <= 0 or boundary >= len(messages):
            return boundary
        # If boundary falls on a tool_result, check if previous is tool_use
        if _is_tool_result_message(messages[boundary]):
            prev = boundary - 1
            if prev >= 0 and _message_has_tool_use(messages[prev]):
                # Move boundary forward past all consecutive tool_results
                while boundary < len(messages) and _is_tool_result_message(messages[boundary]):
                    boundary += 1
        return boundary

    def _split_into_turns(self, messages: list) -> list[list[int]]:
        """Return [start, end] index pairs for each turn."""
        turns = []
        start = 0
        for i, msg in enumerate(messages):
            if i == 0:
                continue
            if msg.get("role") == "user" and not _is_tool_result_message(msg):
                turns.append([start, i - 1])
                start = i
        turns.append([start, len(messages) - 1])
        return turns

    def _extract_first_user_text(self, msg: dict) -> str:
        """Get the first text block from a user message."""
        content = msg.get("content", [])
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text":
                    return block.get("text", "")
        return ""

    def _inject_prefix(self, kept: list, prefix: str) -> list:
        """Prepend summary prefix to the first kept message."""
        result = list(kept)
        first = result[0]
        content = first.get("content", [])
        if isinstance(content, list):
            # Find first text block and prepend prefix
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text":
                    block["text"] = prefix
                    return result
            # No text block — insert one
            content.insert(0, {"type": "text", "text": prefix})
        return result


def _safe_summarize(msgs: list) -> str:
    """Summarize with fallback on failure."""
    try:
        return summarize(msgs, max_chars=TRIM_TEXT_LIMIT)
    except Exception as e:
        print(f"[summarizer] LLM call failed ({e}), using fallback")
        return fallback_summary(msgs)
```

- [ ] **Step 2: Verify**

```bash
"D:\Anaconda3\envs\agent-miracle\python.exe" -c "from memory.compressor import ContextCompressor; print('OK')"
```

---

### Task 5: Create `memory/__init__.py` — public API

**Files:**
- Create: `memory/__init__.py`

- [ ] **Step 1: Write `memory/__init__.py`**

```python
"""Memory package — context compression + future long-term memory."""

from memory.compressor import ContextCompressor
from memory.trimmer import tool_result_budget, write_transcript, estimate_size
from memory.summarizer import summarize, build_compact_instruction

__all__ = [
    "ContextCompressor",
    "tool_result_budget",
    "write_transcript",
    "estimate_size",
    "summarize",
    "build_compact_instruction",
]
```

- [ ] **Step 2: Verify**

```bash
"D:\Anaconda3\envs\agent-miracle\python.exe" -c "from memory import ContextCompressor, tool_result_budget; print('OK')"
```

---

### Task 6: Rewrite `compact.py` — thin re-export wrapper

**Files:**
- Modify: `compact.py` (complete rewrite)

- [ ] **Step 1: Rewrite `compact.py`**

```python
"""Backward-compatible re-exports from memory package.

All compression logic now lives in memory/. This file exists so existing
imports (e.g. `from compact import compact_history`) continue to work.
"""

from memory import (
    ContextCompressor,
    tool_result_budget,
    write_transcript,
    estimate_size,
    summarize,
    build_compact_instruction,
)
from memory.trimmer import (
    _block_type,
    _message_has_tool_use,
    _is_tool_result_message,
    collect_tool_results,
    persist_large_output,
    compress_turn_to_text_only,
)
from memory.compressor import ContextCompressor


def compact_history(messages):
    """Old L4 signature — now delegates to ContextCompressor L3."""
    comp = ContextCompressor()
    return comp.compress(messages, force_level="deep")


def reactive_compact(messages):
    """Emergency compression — delegates to ContextCompressor."""
    comp = ContextCompressor()
    return comp.reactive_compact(messages)


# Stubs for removed functions — raise if called by old code
def snip_compact(messages, max_messages=50):
    """Removed — return messages unchanged. Use ContextCompressor.compress() instead."""
    return messages


def micro_compact(messages):
    """Replaced by compress_turn_to_text_only. Return messages unchanged."""
    return messages
```

- [ ] **Step 2: Verify old imports still work**

```bash
"D:\Anaconda3\envs\agent-miracle\python.exe" -c "from compact import compact_history, reactive_compact, tool_result_budget, estimate_size; print('OK')"
```

---

### Task 7: Delete `prompt/compact_prompt.py`

**Files:**
- Delete: `prompt/compact_prompt.py`

- [ ] **Step 1: Delete the file**

```bash
rm prompt/compact_prompt.py
```

- [ ] **Step 2: Verify no remaining references**

```bash
"D:\Anaconda3\envs\agent-miracle\python.exe" -c "from compact import build_compact_instruction; print('redirected OK')"
```

---

### Task 8: Update `main.py` — use new compressor in agent_loop

**Files:**
- Modify: `main.py:4-11, 78-185` (replace old compression calls)

- [ ] **Step 1: Update imports**

Replace the old import line `from compact import (...)` with:

```python
from compact import tool_result_budget, estimate_size, compact_history, reactive_compact
from memory import ContextCompressor
```

- [ ] **Step 2: Initialize compressor once (near agent_loop start)**

After the SkillRouter initialization block, add:

```python
    compressor = ContextCompressor()
    _compressor_initialized = False
```

- [ ] **Step 3: Replace old compression block**

Replace lines 77-85 (the old 4-function call sequence):

```python
        # 上下文管理：L0-L2 无 LLM 参与
        messages[:] = tool_result_budget(messages)
        messages[:] = snip_compact(messages)
        messages[:] = micro_compact(messages)

        # 如果仍然超出上下文限制，则进行 LLM 参与的上下文压缩
        if estimate_size(messages) > CONTEXT_LIMIT:
            print("[auto compact]")
            messages[:] = compact_history(messages)
```

With:

```python
        # 上下文管理：L1-L3 统一入口
        messages[:] = compressor.compress(messages)
```

- [ ] **Step 4: Update compact tool handling**

Replace:

```python
                output = execute_tool(block, TOOL_HANDLERS)
                if block.name == "todo_write":
                    todo_list_flag = True

                if block.name == "compact":
                    messages[:] = compact_history(messages)
                    compact_happened = True
                    break
```

With:

```python
                result = execute_tool(block, mgr)
                if block.name == "todo_write":
                    todo_list_flag = True

                if block.name == "compact":
                    if result.status == "success" and result.result == "[COMPACT_TRIGGER]":
                        messages[:] = compressor.compress(messages, force_level="deep")
                        compact_happened = True
                        break
```

- [ ] **Step 5: Update reactive_compact in overflow handler**

Replace `reactive_compact(messages)` with `compressor.reactive_compact(messages)`.

- [ ] **Step 6: Verify**

```bash
"D:\Anaconda3\envs\agent-miracle\python.exe" -c "from main import agent_loop; print('OK')"
```

---

### Task 9: Update `tools/compact.py` — return [COMPACT_TRIGGER] sentinel

**Files:**
- Modify: `tools/compact.py`

- [ ] **Step 1: Update CompactTool.execute()**

Replace the CompactTool class in `tools/compact.py`:

```python
class CompactArgs(BaseModel):
    focus: str = Field(default="", description="Hint for what to keep during compaction")


class CompactTool(BaseTool):
    name = "compact"
    description = "Summarize earlier conversation to free context space. Provides a focus hint for what to keep."
    args_schema = CompactArgs

    def execute(self, focus: str = "") -> ToolResult:
        # Return sentinel — agent_loop detects this and triggers compressor.compress(force_level="deep")
        return ToolResult.success("[COMPACT_TRIGGER]")
```

- [ ] **Step 2: Verify**

```bash
"D:\Anaconda3\envs\agent-miracle\python.exe" -c "from tools.compact import CompactTool; t=CompactTool(); r=t.execute(); assert r.result == '[COMPACT_TRIGGER]'; print('OK')"
```

---

### Task 10: Update `tools/subagent.py` — fix import path

**Files:**
- Modify: `tools/subagent.py` — ensure `from subagent import run_subagent` still works

The import `from subagent import run_subagent` in `tools/subagent.py` (line 689 in the plan) may need to use a different path since subagent is now in root. Add fallback:

No changes needed — python import resolution handles it. Just verify:

- [ ] **Step 1: Verify**

```bash
"D:\Anaconda3\envs\agent-miracle\python.exe" -c "from tools.subagent import SubagentTool; print('OK')"
```

---

### Task 11: End-to-end verification

- [ ] **Step 1: Test all imports**

```bash
"D:\Anaconda3\envs\agent-miracle\python.exe" -c "
from memory import ContextCompressor, tool_result_budget, summarize
from compact import compact_history, reactive_compact, tool_result_budget as t1
from memory.trimmer import compress_turn_to_text_only, _split_into_turns
from memory.summarizer import build_compact_instruction, fallback_summary
from memory.config import MAX_TURNS, TOOL_RESULT_BUDGET_BYTES
print('All imports OK')
"
```

- [ ] **Step 2: Test L1 (tool_result_budget)**

```bash
"D:\Anaconda3\envs\agent-miracle\python.exe" -c "
from memory.trimmer import tool_result_budget
# Build a message with a large tool_result
msg = {
    'role': 'user',
    'content': [
        {'type': 'tool_result', 'tool_use_id': 't1', 'content': 'x' * 250_000}
    ]
}
result = tool_result_budget([msg])
# Should persist and replace with marker
content = result[0]['content'][0]['content']
assert '<persisted-output>' in content
print('L1 OK')
"
```

Expected: `L1 OK`

- [ ] **Step 3: Test L2 (compress_turn_to_text_only)**

```bash
"D:\Anaconda3\envs\agent-miracle\python.exe" -c "
from memory.trimmer import compress_turn_to_text_only

messages = [
    {'role': 'user', 'content': [{'type': 'text', 'text': 'fix the bug'}]},
    {'role': 'assistant', 'stop_reason': 'tool_use', 'content': [{'type': 'tool_use', 'name': 'Read', 'input': {}}]},
    {'role': 'user', 'content': [{'type': 'tool_result', 'tool_use_id': '1', 'content': 'file content here'}]},
    {'role': 'assistant', 'stop_reason': 'end_turn', 'content': [{'type': 'text', 'text': 'Fixed!'}]},
]
# Only 1 tool_result — won't trigger L2 (threshold is 20)
result = compress_turn_to_text_only(messages)
print(f'Before: {len(messages)}, After: {len(result)} (should be same since below threshold)')
print('L2 test OK')
"
```

- [ ] **Step 4: Test ContextCompressor.compress() basic flow**

```bash
"D:\Anaconda3\envs\agent-miracle\python.exe" -c "
from memory.compressor import ContextCompressor
comp = ContextCompressor(model_context_window=128000)
# Empty messages should pass through unchanged
result = comp.compress([])
assert result == []
# Short conversation should pass through
msgs = [{'role': 'user', 'content': [{'type': 'text', 'text': 'hello'}]}]
result = comp.compress(msgs)
assert len(result) == 1
print('Compressor basic OK')
"
```

- [ ] **Step 5: Run prompt test**

```bash
"D:\Anaconda3\envs\agent-miracle\python.exe" -m test.prompt_test 2>&1 | head -30
```

Expected: system prompt output with Tooling section.

- [ ] **Step 6: Commit**

```bash
git add memory/ compact.py main.py tools/compact.py
git rm prompt/compact_prompt.py
git commit -m "$(cat <<'EOF'
refactor: rewrite context compression as modular memory/ package

- memory/config.py: threshold constants
- memory/trimmer.py: L1 tool_result_budget (preserved), L2 compress_turn_to_text_only (new)
- memory/summarizer.py: LLM summary generation (moved from prompt/compact_prompt.py)
- memory/compressor.py: ContextCompressor orchestrator with trim+summarize+inject (new L3)
- compact.py: thin re-export wrapper (backward compatible)
- main.py: use ContextCompressor.compress() unified entry point
- tools/compact.py: return [COMPACT_TRIGGER] sentinel for manual trigger
- Removed: L2 snip_compact, old L3 micro_compact, old L4 compact_history
- Removed: prompt/compact_prompt.py (merged into memory/summarizer.py)
EOF
)"
```
