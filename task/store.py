"""File-based persistence: load, save, ID generation, highwatermark."""

import json
import random
import threading
import time
from pathlib import Path

from task.config import TASKS_DIR
from task.models import TaskType, Task

TASKS_DIR.mkdir(exist_ok=True)

_hw_lock = threading.Lock()


def _gen_id(task_type: TaskType) -> str:
    """Generate unique {prefix}{seq} ID with per-type highwatermark."""
    hw_path = TASKS_DIR / f"{task_type.value}_highwatermark"
    with _hw_lock:
        try:
            seq = int(hw_path.read_text("utf-8").strip())
        except (FileNotFoundError, ValueError):
            seq = 0
        seq += 1
        hw_path.write_text(str(seq), "utf-8")
    return f"{task_type.value}{seq}"


def _gen_group_id() -> str:
    """Generate unique group identifier for a batch of related tasks."""
    return f"grp_{int(time.time())}_{random.randint(0, 9999):04d}"


def _task_path(task_id: str) -> Path:
    return TASKS_DIR / f"{task_id}.json"


def _is_task_file(path: Path) -> bool:
    """True if this is a task JSON file (not a highwatermark or lock file)."""
    return path.suffix == ".json" and not path.stem.endswith("_highwatermark")


def load_task(task_id: str) -> Task:
    from task.models import _validate_task_id, TaskStatus
    _validate_task_id(task_id)
    data = json.loads(_task_path(task_id).read_text("utf-8"))
    data["type"] = TaskType(data["type"])
    data["status"] = TaskStatus(data["status"])
    return Task(**data)


def save_task(task: Task) -> None:
    """Persist task to disk. The 'blocks' field is never stored -- it's computed."""
    from dataclasses import asdict
    data = {k: v for k, v in asdict(task).items() if k != "blocks"}
    _task_path(task.id).write_text(
        json.dumps(data, indent=2, ensure_ascii=False), "utf-8"
    )
