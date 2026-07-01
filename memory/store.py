"""记忆文件 I/O 层 — 负责记忆文件的读写、索引、删除等操作。"""

import time
from datetime import datetime
from pathlib import Path

import yaml

from memory.config import MEMORY_DIR, MEMORY_INDEX, MEMORY_TYPES, MemoryType


def _read_text_safe(path: Path) -> str:
    """读取文本文件，依次尝试 UTF-8 → GBK → GB2312 → latin-1。"""
    for enc in ("utf-8", "gbk", "gb2312", "latin-1"):
        try:
            return path.read_text(encoding=enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return path.read_text(encoding="latin-1")  # 兜底，绝不会失败


def write_memory_file(type: str | MemoryType, name_slug: str, description: str, body: str,
                      time_str: str | None = None,
                      timestamp: float | None = None) -> str:
    """Write a memory file under .memory/{type}/{name_slug}.md.

    Auto-generates time_str (Chinese date format) and timestamp (epoch)
    if not provided.  Returns a relative path from MEMORY_DIR.
    """
    type = str(type)
    if time_str is None:
        now = datetime.now()
        time_str = f"{now.year}年{now.month}月{now.day}号"
    if timestamp is None:
        timestamp = int(time.time())

    type_dir = MEMORY_DIR / type
    type_dir.mkdir(parents=True, exist_ok=True)

    filepath = type_dir / f"{name_slug}.md"
    filepath.write_text(
        "---\n"
        f"name: {name_slug}\n"
        f"description: {description}\n"
        f"type: {type}\n"
        f"time: {time_str}\n"
        f"timestamp: {timestamp}\n"
        "---\n"
        f"\n{body}\n",
        encoding="utf-8"
    )

    _rebuild_index()
    return str(filepath.relative_to(MEMORY_DIR))


def read_memory_index() -> dict[str, list[str]]:
    """Parse MEMORY.md and return {type: [entry_lines]}.

    Each entry is a raw line string such as
    ``- [name](relative/path.md) -- description``.
    """
    result = {t: [] for t in MEMORY_TYPES}
    if not MEMORY_INDEX.exists():
        return result

    text = _read_text_safe(MEMORY_INDEX)
    current_type = None
    for line in text.splitlines():
        if line.startswith("## "):
            section_name = line[3:].strip()
            current_type = section_name if section_name in result else None
        elif line.startswith("- ") and current_type is not None:
            result[current_type].append(line[2:].strip())
    return result


def read_memory_file(path: str) -> str | None:
    """Read full content (frontmatter + body) of a memory file.

    *path* is relative to MEMORY_DIR (e.g. ``user/my_slug.md``).
    Returns None if the file does not exist.
    """
    p = MEMORY_DIR / path
    if not p.exists():
        return None
    return _read_text_safe(p)


def read_memory_frontmatter(path: str) -> dict[str, str | float]:
    """Parse YAML frontmatter between ``---`` markers.

    Returns an empty dict when the file does not exist or has no
    valid frontmatter.
    """
    p = MEMORY_DIR / path
    if not p.exists():
        return {}

    text = _read_text_safe(p)
    if not text.startswith("---"):
        return {}

    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}

    try:
        meta = yaml.safe_load(parts[1])
        return meta if isinstance(meta, dict) else {}
    except yaml.YAMLError:
        return {}


def list_memory_files(type: str | MemoryType | None = None) -> list[Path]:
    """List memory file paths, optionally filtered by *type*.

    When *type* is None all standard-type directories are searched.
    """
    if type is not None:
        type = str(type)
        d = MEMORY_DIR / type
        return sorted(d.glob("*.md")) if d.exists() else []

    files: list[Path] = []
    for t in MEMORY_TYPES:
        d = MEMORY_DIR / t
        if d.exists():
            files.extend(sorted(d.glob("*.md")))
    return files


def delete_memory_file(path: str):
    """Delete a memory .md file and rebuild MEMORY.md.

    *path* is relative to MEMORY_DIR.
    """
    p = MEMORY_DIR / path
    if p.exists():
        p.unlink()

    # 清理空目录
    if p.parent != MEMORY_DIR:
        try:
            p.parent.rmdir()  # only succeeds when empty
        except OSError:
            pass

    _rebuild_index()


def update_memory_index(type: str | MemoryType, entry: dict[str, str]) -> None:
    """Append an entry line under the ``## {type}`` section in MEMORY.md.

    *entry* is a line fragment such as ``[name](relative/path.md) -- desc``.
    Rebuilds the full index from disk for simplicity.
    """
    _rebuild_index()


# ── helpers ─────────────────────────────────────────────────────────────

def _rebuild_index() -> None:
    """Scan all memory files on disk and rewrite MEMORY.md."""
    sections = {t: [] for t in MEMORY_TYPES}

    for t in MEMORY_TYPES:
        type_dir = MEMORY_DIR / t
        if not type_dir.exists():
            continue
        for f in sorted(type_dir.glob("*.md")):
            raw = _read_text_safe(f)
            meta, _ = _parse_frontmatter_no_yaml(raw)
            name = meta.get("name", f.stem)
            desc = meta.get("description", "")
            relative = Path(t) / f.name
            sections[t].append(
                f"- [{name}]({relative.as_posix()}) — {desc}"
            )

    lines: list[str] = []
    for t in MEMORY_TYPES:
        lines.append(f"## {t}")
        if sections[t]:
            lines.extend(sections[t])
        lines.append("")  # trailing blank line

    MEMORY_INDEX.write_text("\n".join(lines), encoding="utf-8")


def _parse_frontmatter_no_yaml(text: str) -> tuple[dict[str, str], str]:
    """Minimal key-value frontmatter parser (no yaml dependency).

    Returns (meta_dict, body).
    """
    if not text.startswith("---"):
        return {}, text
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}, text
    meta = {}
    for line in parts[1].strip().splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip().strip('"').strip("'")
    return meta, parts[2].strip()
