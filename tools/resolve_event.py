"""ResolveEvent tool — 主智能体裁决子智能体上报的事件。"""

import asyncio

from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult


class ResolveEventArgs(BaseModel):
    event_id: str = Field(
        description="要裁决的事件 ID，来自子智能体 paused 消息中的 event_id"
    )
    approved: bool = Field(
        description="是否批准该操作"
    )
    reason: str = Field(
        default="",
        description="拒绝原因（approved=false 时填写）"
    )


class ResolveEventTool(BaseTool):
    """主智能体通过此工具裁决子智能体上报的权限事件。

    调用形式：
      resolve_event(event_id="evt_001", approved=True)
      resolve_event(event_id="evt_001", approved=False, reason="危险操作")

    流程：
      1. 从 EventBus 取出 SubAgentState
      2. 调用 runner.resume(state, approved, reason) 恢复执行
      3. 返回子智能体继续执行后的最终结果
    """

    name = "resolve_event"
    description = (
        "裁决子智能体上报的权限事件。"
        "当子智能体暂停并返回 <subagent_paused> 时，"
        "用此工具批准或拒绝请求的操作。"
    )
    args_schema = ResolveEventArgs
    risk_level: int = 2
    checkpointable: bool = True

    def validate_args(self, **kwargs) -> str | None:
        event_id = kwargs.get("event_id", "").strip()
        if not event_id:
            return "event_id is required"
        return None

    def execute(self, event_id: str, approved: bool,
                reason: str = "") -> ToolResult:
        from subagents.event_bus import get_bus
        from subagents import get_runner

        bus = get_bus()
        try:
            state = bus.resolve(event_id)
        except KeyError as e:
            return ToolResult.fail(str(e))

        runner = get_runner()
        if runner is None:
            return ToolResult.fail(
                "Sub-agent system not initialized."
            )

        try:
            output = asyncio.run(runner.resume(state, approved, reason))
            return ToolResult.success(output)
        except Exception as e:
            return ToolResult.fail(f"Resume error: {e}")
