"""Memory package — context compression + future long-term memory."""

# Backward-compatible re-exports from old memory.py (shadowed by this package)
import importlib.util
import os

_old_memory_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "memory.py")
_spec = importlib.util.spec_from_file_location("_old_memory", _old_memory_path)
_old_memory = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_old_memory)

read_memory_index = _old_memory.read_memory_index
extract_memories = _old_memory.extract_memories
consolidate_memories = _old_memory.consolidate_memories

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
    "read_memory_index",
    "extract_memories",
    "consolidate_memories",
]
