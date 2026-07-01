"""L1→L2→L3 压缩流水线编排。

ContextCompressor.compress()  统一入口
  → L1: tool_result_budget       预算（大结果存盘）
  → L2: compress_turn_to_text_only  剥离（去工具链）
  → L3: _trim_summarize_inject      修剪+摘要+注入

支持自动触发、强制触发、API 溢出应急三种模式。
"""

from typing import Callable
from compact.config import (
    MAX_TURNS, TOKEN_RATIO, RETENTION_RATIO,
    MIN_TRIM_TURNS, MIN_KEEP_TURNS, TRIM_TEXT_LIMIT,
    REACTIVE_KEEP_TURNS,
)
from compact.micro_compact import (
    tool_result_budget, compress_turn_to_text_only,
    write_transcript, _count_tool_results, _message_has_tool_use,
    _is_tool_result_message, estimate_size,
)
from compact.summary_compact import summarize, fallback_summary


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

        L1 (budget) always runs first.
        Then L2 (light) runs if tool_results > threshold AND deep is not forced.
        Then L3 (deep) runs if rounds/tokens exceed threshold OR forced.
        L2 and L3 are sequential, not exclusive — L2 cleans intra-turn,
        L3 handles cross-turn trim+summarize+inject.
        """
        # L1: always
        messages = tool_result_budget(messages)

        # Determine what to run
        run_l2 = False
        run_l3 = False

        if force_level == "deep":
            run_l3 = True
        elif force_level == "light":
            run_l2 = True
        else:
            # Auto-detect: L2 runs if trigger met, L3 runs if trigger met
            run_l2 = self._should_light_compress(messages)
            run_l3 = self._should_deep_compress(messages)

        # L2: light compress (no LLM) — strip tool chains from completed turns
        if run_l2:
            messages = self._light_compress(messages)

        # L3: deep compress (LLM) — trim old turns + summarize + inject
        if run_l3:
            messages = self._deep_compress(messages)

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
        count = 0
        for msg in messages:
            if msg.get("role") == "assistant":
                stop = msg.get("stop_reason", "") if isinstance(msg, dict) else getattr(msg, "stop_reason", "")
                if stop != "tool_use":
                    count += 1
        return count

    def _estimate_tokens(self, messages: list) -> int:
        return estimate_size(messages) // 4

    # ── compression ──

    def _light_compress(self, messages: list) -> list:
        return compress_turn_to_text_only(messages)

    def _deep_compress(self, messages: list) -> list:
        return self._trim_summarize_inject(messages)

    # ── L3: trim + summarize + inject ──

    def _trim_summarize_inject(self, messages: list) -> list:
        turns = self._split_into_turns(messages)
        if len(turns) < MIN_TRIM_TURNS + MIN_KEEP_TURNS:
            return messages

        retention_limit = int(self.model_context_window * RETENTION_RATIO)
        boundary_idx = self._compute_retention_boundary(messages, retention_limit)
        boundary_idx = self._snap_boundary_to_turn(messages, boundary_idx)

        if boundary_idx < 3:
            return messages

        trimmed = messages[:boundary_idx]
        kept = messages[boundary_idx:]

        if len(self._split_into_turns(trimmed)) < MIN_TRIM_TURNS:
            return messages
        if len(self._split_into_turns(kept)) < MIN_KEEP_TURNS:
            return self._light_compress(messages)

        write_transcript(messages)
        summary = _safe_summarize(trimmed)

        first_kept_text = self._extract_first_user_text(kept[0])
        prefix_text = (
            f"[System: Summary of previous conversation]\n\n"
            f"{summary}\n\n"
            f"Recent conversation continues below.\n"
            f"---\n"
            f"{first_kept_text}"
        )

        result = self._inject_prefix(kept, prefix_text)

        # Fire callbacks
        for cb in self.on_trim_callbacks:
            try:
                cb(trimmed, summary)
            except Exception:
                pass

        return result

    def _compute_retention_boundary(self, messages: list, limit: int) -> int:
        cumulative = 0
        for i in range(len(messages) - 1, -1, -1):
            cumulative += estimate_size(messages[i]) // 4
            if cumulative > limit:
                return i + 1
        return 0

    def _snap_boundary_to_turn(self, messages: list, boundary: int) -> int:
        if boundary <= 0 or boundary >= len(messages):
            return boundary
        if _is_tool_result_message(messages[boundary]):
            prev = boundary - 1
            if prev >= 0 and _message_has_tool_use(messages[prev]):
                while boundary < len(messages) and _is_tool_result_message(messages[boundary]):
                    boundary += 1
        return boundary

    def _split_into_turns(self, messages: list) -> list:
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
        content = msg.get("content", [])
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text":
                    return block.get("text", "")
        return ""

    def _inject_prefix(self, kept: list, prefix: str) -> list:
        result = list(kept)
        first = result[0]
        content = first.get("content", [])
        if isinstance(content, list):
            for block in content:
                if isinstance(block, dict) and block.get("type") == "text":
                    block["text"] = prefix
                    return result
            content.insert(0, {"type": "text", "text": prefix})
        return result


def _safe_summarize(msgs: list) -> str:
    """Summarize with fallback on failure."""
    try:
        return summarize(msgs, max_chars=TRIM_TEXT_LIMIT)
    except Exception as e:
        print(f"[summarizer] LLM call failed ({e}), using fallback")
        return fallback_summary(msgs)
