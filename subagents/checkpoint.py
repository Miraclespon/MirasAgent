"""子智能体执行状态 Checkpoint 管理。

存储路径: .checkpoints/subagents/sub_{run_id}.json (单文件覆盖)
与现有文件回滚 checkpoint (checkpoint/manager.py) 共享父目录但独立隔离。
"""

from __future__ import annotations

import json as _json
import threading
import time
from dataclasses import asdict

from checkpoint.config import CHECKPOINT_DIR
from subagents.state import RunState

_SUBAGENT_CHECKPOINT_DIR = CHECKPOINT_DIR / "subagents"


class CheckpointManager:
    """子 agent 执行状态快照管理。"""

    def __init__(self) -> None:
        self._dir = _SUBAGENT_CHECKPOINT_DIR
        self._dir.mkdir(parents=True, exist_ok=True)

    def save(self, state: RunState) -> bool:
        """覆盖写入 sub_{run_id}.json。成功返回 True，失败返回 False。"""
        state.touch()
        filepath = self._dir / f"sub_{state.run_id}.json"
        try:
            filepath.write_text(
                _json.dumps(asdict(state), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            return True
        except Exception:
            return False

    def load(self, run_id: str) -> RunState | None:
        """加载快照，文件不存在返回 None。"""
        filepath = self._dir / f"sub_{run_id}.json"
        if not filepath.exists():
            return None
        try:
            data = _json.loads(filepath.read_text(encoding="utf-8"))
            return RunState(**data)
        except Exception:
            return None

    def delete(self, run_id: str) -> None:
        """子 agent 正常结束后清理快照。"""
        filepath = self._dir / f"sub_{run_id}.json"
        try:
            if filepath.exists():
                filepath.unlink()
        except Exception:
            pass

    def resolve_from_checkpoint(self, event_id: str) -> RunState | None:
        """按 event_id 在 pending_block 中搜索快照——供内存丢失后磁盘恢复。"""
        for f in self._dir.glob("sub_*.json"):
            try:
                data = _json.loads(f.read_text(encoding="utf-8"))
                pb = data.get("pending_block")
                if pb and pb.get("event_id") == event_id:
                    return RunState(**data)
            except Exception:
                pass
        return None

    def list_pending(self) -> list[RunState]:
        """列出所有 pending_block 不为空的快照——供崩溃恢复。"""
        result: list[RunState] = []
        for f in self._dir.glob("sub_*.json"):
            try:
                data = _json.loads(f.read_text(encoding="utf-8"))
                state = RunState(**data)
                if state.pending_block is not None:
                    result.append(state)
            except Exception:
                pass
        return result

    def cleanup(self, max_age_hours: int = 24) -> int:
        """清理超过保留时间的旧快照，返回清理数量。"""
        cutoff = time.time() - max_age_hours * 3600
        removed = 0
        for f in self._dir.glob("sub_*.json"):
            try:
                if f.stat().st_mtime < cutoff:
                    f.unlink()
                    removed += 1
            except Exception:
                pass
        return removed


# 全局单例
_mgr: CheckpointManager | None = None
_lock = threading.Lock()


def get_checkpoint_manager() -> CheckpointManager:
    """获取 CheckpointManager 全局单例（线程安全）。"""
    global _mgr
    if _mgr is None:
        with _lock:
            if _mgr is None:
                _mgr = CheckpointManager()
    return _mgr
