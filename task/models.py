"""Task data model: enums and dataclass."""

import re
from dataclasses import dataclass, field
from enum import Enum


class TaskType(str, Enum):
    """Task type determines ID prefix and storage namespace."""
    GENERAL = "t"
    BASH = "b"
    AGENT = "a"


class TaskStatus(str, Enum):
    """Task lifecycle states."""
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"
    COMPLETED = "completed"


@dataclass
class Task:
    id: str
    type: TaskType
    group_id: str
    subject: str
    description: str
    status: TaskStatus
    owner: str | None
    blockedBy: list[str]
    created_at: str
    subagent_type: str | None = None  # 由哪种子智能体执行，None=主智能体手动执行
    blocks: list[str] = field(default_factory=list)  # computed, never persisted


_TASK_ID_RE = re.compile(r'^[tab]\d+$')


def _validate_task_id(task_id: str) -> None:
    """Reject task IDs that could escape the .tasks directory."""
    if not _TASK_ID_RE.match(task_id):
        raise ValueError(f"Invalid task_id: {task_id!r}")
