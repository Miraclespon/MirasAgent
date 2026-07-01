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
from memory.micro_compact import (
    _block_type,
    _message_has_tool_use,
    _is_tool_result_message,
    collect_tool_results,
    persist_large_output,
    compress_turn_to_text_only,
)
from memory.pipeline import ContextCompressor


def compact_history(messages):
    """Old L4 signature — now delegates to ContextCompressor L3."""
    comp = ContextCompressor()
    return comp.compress(messages, force_level="deep")


def reactive_compact(messages):
    """Emergency compression — delegates to ContextCompressor."""
    comp = ContextCompressor()
    return comp.reactive_compact(messages)


# Stubs for removed functions — return messages unchanged
def snip_compact(messages, max_messages=50):
    """Removed — return messages unchanged. Use ContextCompressor.compress() instead."""
    return messages


def micro_compact(messages):
    """Replaced by compress_turn_to_text_only. Return messages unchanged."""
    return messages
