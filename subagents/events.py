"""事件系统类型 — PauseExecution 异常 + SubAgentState 暂停上下文。"""

from __future__ import annotations

from dataclasses import dataclass, field


class PauseExecution(Exception):
    """子智能体暂停信号。runner 内部抛出，SubagentTool 捕获。

    携带 event_id + 暂停时的完整执行上下文，
    SubagentTool 将状态存入 EventBus，主智能体裁决后恢复。
    """

    def __init__(self, event_id: str, event_type: str,
                 payload: dict, state: SubAgentState):
        super().__init__(f"[{event_type}] {event_id}")
        self.event_id = event_id
        self.event_type = event_type
        self.payload = payload
        self.state = state


@dataclass
class SubAgentState:
    """暂停时的完整执行上下文，用于恢复。

    保存当前消息历史、待裁决的工具调用信息、已消耗轮次，
    resume() 据此从暂停点继续。
    """

    messages: list[dict]              # 暂停时的消息历史（含最后一条 assistant 消息）
    spec_name: str                    # SubAgentSpec.name，恢复时重新 lookup
    pending_block_id: str             # tool_use 块 ID
    pending_block_tool: str           # 工具名
    pending_block_args: dict          # 工具参数
    turns_used: int = 0               # 已消耗轮次
    event_id: str = ""                # 由 EventBus.emit() 回填
    run_id: str = ""                  # 关联的 dispatch_id
    messages_json: str = ""           # messages 的 JSON 序列化，emit() 前由 runner 填充
