"""Subagent tool — 动态创建临时子智能体，同步执行返回结果。

静态注册的子智能体走任务板：
  create_task(subagent_type="researcher", subject="...", description="...")
  → pool idle loop 自动认领执行 → 下一轮任务板显示完成
"""

import asyncio

from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult


class SubagentArgs(BaseModel):
    name: str = Field(
        description="临时子智能体的名称"
    )
    system_prompt: str = Field(
        description="临时子智能体的系统提示词"
    )
    description: str = Field(
        description="交给子智能体的任务描述"
    )
    tools: list[str] | None = Field(
        default=None,
        description="可用工具名列表，默认 ['grep', 'glob', 'read_file']"
    )
    max_risk: int | None = Field(
        default=None,
        description="权限上限，默认 2"
    )


class SubagentTool(BaseTool):
    """动态创建临时子智能体，同步执行并返回最终文本。

    用法：
      subagent(name="tmp_searcher", system_prompt="你是搜索专家...",
               description="搜索所有包含 TODO 的文件")

    注意：要用注册表里的静态子智能体，请通过任务板委派：
      create_task(subagent_type="researcher", subject="...", description="...")
    """

    name = "subagent"
    description = (
        "动态创建临时子智能体执行一次性任务。"
        "要委派任务给注册表里的静态子智能体，使用 "
        "create_task(subagent_type=\"<name>\", ...) 通过任务板自动调度。"
    )
    args_schema = SubagentArgs
    risk_level: int = 2
    checkpointable: bool = True

    def validate_args(self, **kwargs) -> str | None:
        name = kwargs.get("name", "").strip() if kwargs.get("name") else ""
        system_prompt = kwargs.get("system_prompt", "").strip() if kwargs.get("system_prompt") else ""
        desc = kwargs.get("description", "").strip()

        if not name:
            return "name is required"
        if not system_prompt:
            return "system_prompt is required"
        if not desc:
            return "description is required and must not be empty"
        if len(desc) > 5000:
            return f"description too long ({len(desc)} chars, max 5000)"
        return None

    def execute(
        self, name: str, system_prompt: str, description: str,
        tools: list[str] | None = None,
        max_risk: int | None = None,
    ) -> ToolResult:
        from subagents import get_runner
        from subagents.events import PauseExecution
        from subagents.spec import SubAgentSpec

        runner = get_runner()
        if runner is None:
            return ToolResult.fail(
                "Sub-agent system not initialized. Call init_subagents() first."
            )

        spec = SubAgentSpec(
            name=name,
            description="",
            system_prompt=system_prompt,
            tools=tools or ["grep", "glob", "read_file"],
            max_risk=max_risk or 2,
        )

        try:
            output = asyncio.run(runner.run(spec, description))
            return ToolResult.success(output)
        except PauseExecution as pause:
            from utils.utils import create_xml
            lines = [
                f"event_id: {pause.event_id}",
                f"event_type: {pause.event_type}",
                f"subagent: {spec.name}",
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
