"""检查点管理器 — 内存栈存储文件变更前的内容。"""

import threading
from pathlib import Path

# {file_path: [content_stack]}  — 栈顶是最近一次变更前的内容
_checkpoints: dict[str, list[str | None]] = {}
_lock = threading.Lock()


def save_checkpoint(file_path: str) -> None:
    """在文件被修改前保存当前内容。如果文件不存在则 push None（标记为新建）。"""
    p = Path(file_path)
    try:
        content = p.read_text(encoding="utf-8") if p.exists() else None
    except Exception:
        content = None

    key = str(p.resolve())
    with _lock:
        _checkpoints.setdefault(key, []).append(content)


def rollback_file(file_path: str) -> tuple[bool, str]:
    """
    回滚单个文件到最后一次 save_checkpoint 之前的状态。
    返回 (成功, 消息)。
    """
    p = Path(file_path).resolve()
    key = str(p)

    with _lock:
        stack = _checkpoints.get(key)
        if not stack:
            return False, f"没有 {file_path} 的检查点记录"

        previous = stack.pop()
        if not stack:
            del _checkpoints[key]

    try:
        if previous is None:
            # 文件是新建的 → 删除
            if p.exists():
                p.unlink()
            return True, f"已删除新建文件 {file_path}"
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(previous, encoding="utf-8")
            return True, f"已回滚 {file_path} 到上一个版本"
    except Exception as e:
        return False, f"回滚 {file_path} 失败: {e}"


def rollback_all() -> tuple[int, list[str]]:
    """
    回滚所有检查点文件到会话开始前的状态。
    返回 (回滚数量, 消息列表)。
    """
    with _lock:
        files = list(_checkpoints.keys())

    results = []
    for f in files:
        ok, msg = rollback_file(f)
        results.append(msg)

    count = len([r for r in results if "已" in r])
    return count, results
