"""Subagent tool — 主智能体通过此工具将任务委派给子智能体。"""

import asyncio

from pydantic import BaseModel, Field
from subagents.events import PauseExecution
from .base import BaseTool, ToolResult


class SubagentArgs(BaseModel):
    subagent_type: str = Field(
        description="要调用的子智能体名称，必须从 <available_subagents> 列表中选择"
    )
    description: str = Field(
        description="交给子智能体的具体任务描述。要明确、具体，子智能体据此独立完成。"
    )


class SubagentTool(BaseTool):
    """主智能体通过此工具将任务委派给子智能体。

    LLM 调用形式：
      subagent(subagent_type="search_helper", description="搜索 Python 异步编程资料")

    流程：
      1. 从 registry 取出 SubAgentSpec
      2. 调用 runner.run(spec, description) 异步执行
      3. 返回子智能体的最终文本结果
    """

    name = "subagent"
    description = (
        "将复杂任务委派给专门的子智能体执行。"
        "可用的 subagent_type 列表见系统提示词中的 <available_subagents>。"
        "子智能体会独立完成子任务，返回最终结论。"
    )
    args_schema = SubagentArgs
    risk_level: int = 2
    checkpointable: bool = True

    def validate_args(self, **kwargs) -> str | None:
        subagent_type = kwargs.get("subagent_type", "").strip()
        desc = kwargs.get("description", "").strip()
        if not subagent_type:
            return "subagent_type is required"
        if not desc:
            return "description is required and must not be empty"
        if len(desc) > 5000:
            return f"description too long ({len(desc)} chars, max 5000)"
        return None

    def execute(self, subagent_type: str, description: str) -> ToolResult:
        from subagents import get_registry, get_runner

        registry = get_registry()
        runner = get_runner()

        if registry is None or runner is None:
            return ToolResult.fail(
                "Sub-agent system not initialized. Call init_subagents() first."
            )

        try:
            spec = registry.get(subagent_type)
        except KeyError as e:
            return ToolResult.fail(str(e))

        try:
            output = asyncio.run(runner.run(spec, description))
            return ToolResult.success(output)
        except PauseExecution as pause:
            from utils.utils import create_xml
            lines = [
                f"event_id: {pause.event_id}",
                f"event_type: {pause.event_type}",
                f"subagent: {subagent_type}",
                f"tool: {pause.payload.get('tool')}",
                f"args: {pause.payload.get('args')}",
                f"risk_level: L{pause.payload.get('risk_level')}",
                f"max_risk: L{pause.payload.get('max_risk')}",
            ]
            paused_xml = create_xml("subagent_paused", lines=lines)
            instruction = (
                f"Call resolve_event(event_id=\"{pause.event_id}\", "
                f"approved=True/False, reason=\"...\") "
                f"to approve or deny this operation."
            )
            return ToolResult.success(f"{paused_xml}\n{instruction}")
        except Exception as e:
            return ToolResult.fail(f"Subagent error: {e}")
