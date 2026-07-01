"""上下文压缩模块 — 管理 agent loop 中的对话窗口大小。"""

from compact.pipeline import ContextCompressor
from compact.micro_compact import tool_result_budget, write_transcript, estimate_size
from compact.summary_compact import summarize, build_compact_instruction

__all__ = [
    "ContextCompressor",
    "tool_result_budget", "write_transcript", "estimate_size",
    "summarize", "build_compact_instruction",
]
