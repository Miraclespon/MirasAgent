"""子智能体执行状态快照数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone


@dataclass
class RunState:
    """子 agent 一次执行的完整快照，可序列化为 JSON。

    每次工具执行后由 runner 覆盖写入 .checkpoints/subagents/。
    """

    run_id: str                          # 唯一标识，与 dispatch_id 一致
    spec_name: str                       # SubAgentSpec.name
    task_description: str                # 用户给的任务描述
    messages_json: str                   # 序列化后的消息历史
    turns_used: int = 0                  # 已消耗轮次
    tokens_used: int = 0                 # 已消耗 token 数（当前固定为 0，预留）
    tool_calls_done: list[str] = field(default_factory=list)  # ["bash:ls", "read:config.py"]
    pending_block: dict | None = None    # 当前被阻塞的工具信息，无暂停则为 None
    created_at: str = ""                 # ISO 格式时间戳
    updated_at: str = ""                 # ISO 格式时间戳

    def __post_init__(self):
        now = datetime.now(timezone.utc).isoformat()
        if not self.created_at:
            self.created_at = now
        if not self.updated_at:
            self.updated_at = now

    def touch(self) -> None:
        """更新 updated_at 时间戳。"""
        self.updated_at = datetime.now(timezone.utc).isoformat()
