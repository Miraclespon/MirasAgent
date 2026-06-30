"""Shared utilities for tools: path safety, output truncation."""

from pathlib import Path
from config import WORKDIR


def safe_path(path_str: str) -> Path:
    """Resolve a path within WORKDIR. Raises if path escapes workspace."""
    p = (WORKDIR / path_str).resolve()
    if not p.is_relative_to(WORKDIR):
        raise ValueError(f"Path escapes workspace: {path_str}")
    return p


def truncate_head(text: str, max_lines: int = 2000, max_bytes: int = 50000) -> tuple[str, dict]:
    """Keep the first N lines/bytes. For read/glob/grep tools.
    Returns (truncated_text, metadata_dict)."""
    info = {"truncated": False, "total_lines": 0, "output_lines": 0, "total_bytes": len(text.encode("utf-8"))}

    raw_bytes = text.encode("utf-8")
    if len(raw_bytes) > max_bytes:
        text = raw_bytes[:max_bytes].decode("utf-8", errors="replace")
        info["truncated"] = True

    lines = text.splitlines()
    info["total_lines"] = len(lines)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        info["truncated"] = True
        info["output_lines"] = len(lines)
    else:
        info["output_lines"] = len(lines)

    return "\n".join(lines), info


def truncate_tail(text: str, max_lines: int = 2000, max_bytes: int = 50000) -> tuple[str, dict]:
    """Keep the last N lines/bytes. For bash tool.
    Returns (truncated_text, metadata_dict)."""
    info = {"truncated": False, "total_lines": 0, "output_lines": 0, "total_bytes": len(text.encode("utf-8"))}

    raw_bytes = text.encode("utf-8")
    if len(raw_bytes) > max_bytes:
        text = raw_bytes[-max_bytes:].decode("utf-8", errors="replace")
        info["truncated"] = True

    lines = text.splitlines()
    info["total_lines"] = len(lines)
    if len(lines) > max_lines:
        lines = lines[-max_lines:]
        info["truncated"] = True
        info["output_lines"] = len(lines)
    else:
        info["output_lines"] = len(lines)

    return "\n".join(lines), info
