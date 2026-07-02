"""审计日志写入器 + 过期清理守护线程。"""

import json
import os
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from config import WORKDIR

AUDIT_DIR = WORKDIR / ".audit"
AUDIT_DIR.mkdir(parents=True, exist_ok=True)

# 当前会话的审计文件
_session_id: str = datetime.now().strftime("%Y%m%d-%H%M%S")
_audit_file: Path = AUDIT_DIR / f"audit-{_session_id}.jsonl"

_write_lock = threading.Lock()
_cleaned: bool = False
_clean_lock = threading.Lock()


def _get_session_file() -> Path:
    """获取当前会话的审计文件路径。"""
    global _audit_file
    return _audit_file


def write_audit(tool_name: str, params_summary: str, status: str) -> None:
    """追加一条审计记录。"""
    entry = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "tool": tool_name,
        "params": params_summary,
        "status": status,
    }
    f = _get_session_file()
    with _write_lock:
        with open(f, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _cleanup_expired() -> None:
    """删除超过 7 天的审计日志文件。每个会话只执行一次。"""
    global _cleaned
    with _clean_lock:
        if _cleaned:
            return
        _cleaned = True

    cutoff = time.time() - 7 * 86400  # 7 天前
    try:
        for f in AUDIT_DIR.glob("audit-*.jsonl"):
            if f.stat().st_mtime < cutoff:
                f.unlink()
    except Exception:
        pass


def cleanup_audit() -> None:
    """启动守护线程清理过期审计日志。Agent 启动时调用一次。"""
    t = threading.Thread(target=_cleanup_expired, daemon=True)
    t.start()


def get_audit_entries(count: int = 20) -> list[dict]:
    """返回当前会话最近 count 条审计记录。"""
    f = _get_session_file()
    if not f.exists():
        return []

    entries = []
    # 从尾部读，取最后 count 行
    with open(f, "r", encoding="utf-8") as fh:
        lines = fh.readlines()
        recent = lines[-count:]
        for line in recent:
            try:
                entries.append(json.loads(line.strip()))
            except json.JSONDecodeError:
                pass
    return entries
