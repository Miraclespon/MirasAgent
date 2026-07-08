"""检查点管理器 — 磁盘持久化文件变更前的内容，支持 7 天过期清理。

存储结构:
    .checkpoints/
        {encoded_abs_path}/
            1      ← 第 1 次快照（栈底）
            2      ← 第 2 次快照
            3      ← 最新快照（栈顶）
"""

import shutil
import threading
import time
from pathlib import Path

from config import WORKDIR
from checkpoint.config import CHECKPOINT_DIR, CHECKPOINT_RETENTION_DAYS

CHECKPOINT_DIR.mkdir(exist_ok=True)

_CLEANED = False
_NEW_FILE_SENTINEL = "__NEW_FILE__"
_seq_lock = threading.Lock()


def _resolve(file_path: str) -> Path:
    """将（可能是相对的）路径按 WORKDIR 解析，与 write/edit 工具保持一致，
    确保检查点 key 和回滚目标都指向文件真实所在的位置。"""
    p = Path(file_path)
    if not p.is_absolute():
        p = WORKDIR / p
    return p.resolve()


def _encode_key(file_path: str) -> str:
    """将绝对路径编码为合法的目录名。"""
    return str(_resolve(file_path)).replace(":", "").replace("\\", "/").replace("/", "_")


def _checkpoint_dir(file_path: str) -> Path:
    d = CHECKPOINT_DIR / _encode_key(file_path)
    d.mkdir(exist_ok=True)
    # 记录原始路径，供 rollback_all 反查
    (d / ".path").write_text(str(_resolve(file_path)), encoding="utf-8")
    return d


# ═══ 公共 API ═══

def _next_seq(checkpoint_dir: Path) -> int:
    """原子递增序号，避免竞态。"""
    seq_file = checkpoint_dir / ".seq"
    with _seq_lock:
        try:
            seq = int(seq_file.read_text(encoding="utf-8").strip())
        except (FileNotFoundError, ValueError):
            seq = 0
        seq += 1
        seq_file.write_text(str(seq), encoding="utf-8")
    return seq


def save_checkpoint(file_path: str) -> None:
    """在文件被修改前保存当前内容到磁盘。如果文件不存在则标记为新建。"""
    p = _resolve(file_path)
    try:
        content = p.read_text(encoding="utf-8") if p.exists() else _NEW_FILE_SENTINEL
    except Exception:
        content = _NEW_FILE_SENTINEL

    d = _checkpoint_dir(file_path)
    seq = _next_seq(d)
    (d / str(seq)).write_text(content, encoding="utf-8")


def rollback_file(file_path: str) -> tuple[bool, str]:
    """回滚单个文件到上一次 save_checkpoint 之前的状态。返回 (成功, 消息)。"""
    d = _checkpoint_dir(file_path)
    if not d.exists():
        return False, f"没有 {file_path} 的检查点记录"

    existing = sorted(int(f.name) for f in d.glob("*") if f.name.isdigit())
    if not existing:
        return False, f"没有 {file_path} 的检查点记录"

    seq = existing[-1]
    snapshot = d / str(seq)
    try:
        content = snapshot.read_text(encoding="utf-8")
    except Exception as e:
        return False, f"读取检查点失败: {e}"

    snapshot.unlink()
    # 该文件没有更多快照了则清理整个目录
    if not any(f.name.isdigit() for f in d.iterdir()):
        for leftover in d.iterdir():
            leftover.unlink()
        d.rmdir()

    p = _resolve(file_path)
    try:
        if content == _NEW_FILE_SENTINEL:
            if p.exists():
                p.unlink()
            return True, f"已删除新建文件 {file_path}"
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(content, encoding="utf-8")
            return True, f"已回滚 {file_path} 到上一个版本"
    except Exception as e:
        return False, f"回滚 {file_path} 失败: {e}"


def rollback_all() -> tuple[int, list[str]]:
    """回滚所有检查点文件到最近一次快照之前的状态。返回 (回滚数量, 消息列表)。"""
    if not CHECKPOINT_DIR.exists():
        return 0, []

    dirs = [d for d in CHECKPOINT_DIR.iterdir() if d.is_dir()]
    results = []
    for d in dirs:
        path_file = d / ".path"
        if path_file.exists():
            file_path = path_file.read_text(encoding="utf-8")
        else:
            file_path = d.name  # fallback
        ok, msg = rollback_file(file_path)
        results.append(msg)

    count = sum(1 for r in results if "已" in r)
    return count, results


def _cleanup_impl() -> int:
    """清理超过保留期的检查点文件。"""
    cutoff = time.time() - CHECKPOINT_RETENTION_DAYS * 86400
    removed = 0
    for d in list(CHECKPOINT_DIR.iterdir()):
        if not d.is_dir():
            continue
        try:
            newest = max((f.stat().st_mtime for f in d.glob("*") if f.name.isdigit()), default=0)
            if newest < cutoff:
                shutil.rmtree(d)
                removed += 1
        except Exception:
            pass
    return removed


def cleanup_checkpoints() -> None:
    """守护线程：空闲时清理过期检查点，一次会话只执行一次。"""
    global _CLEANED
    if _CLEANED:
        return
    _CLEANED = True
    threading.Thread(target=_cleanup_impl, daemon=True).start()
