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

def _split_into_turns(messages) -> list:
    """Group message indices into turns. Returns list of [start_idx, end_idx] pairs."""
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

    completed_turns = turns[:-1]
    indices_to_keep = [True] * len(messages)

    for start, end in completed_turns:
        if not _is_turn_complete(messages, end):
            continue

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
                if last_asst_idx is None:
                    last_asst_idx = i

        if first_user_idx is None:
            continue

        for i in range(start, end + 1):
            if i != first_user_idx and i != last_asst_idx:
                indices_to_keep[i] = False

    return [msg for i, msg in enumerate(messages) if indices_to_keep[i]]
