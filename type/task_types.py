from enum import Enum


class TaskStatus(str, Enum):
    """协议请求的审批状态。"""
    PENDING = "pending"  # 待处理
    CLAIMED = "claimed"  # 已被认领
    IN_PROGRESS = "in_progress"  # 处理中
    COMPLETED = "completed"  # 已完成

    # ==== error ====
    BLOCKED = "blocked"