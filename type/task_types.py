from enum import Enum


class TaskType(str, Enum):
    """Task type determines ID prefix and storage namespace."""
    GENERAL = "t"     # 普通任务
    BASH = "b"        # bash 后台任务
    AGENT = "a"       # agent/teammate 任务


class TaskStatus(str, Enum):
    """Task lifecycle states."""
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"
    COMPLETED = "completed"
