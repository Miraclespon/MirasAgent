"""Subagent tool — 主智能体通过此工具将任务委派给子智能体。"""

import asyncio

from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult


class SubagentArgs(BaseModel):
    # ── 静态模式 ──
    subagent_type: str | None = Field(
        default=None,
        description="注册表里的子智能体名称，从 <available_subagents> 列表中选择"
    )
    # ── 动态模式 ──
    name: str | None = Field(
        default=None,
        description="动态创建：临时子智能体的名称"
    )
    system_prompt: str | None = Field(
        default=None,
        description="动态创建：子智能体的系统提示词"
    )
    tools: list[str] | None = Field(
        default=None,
        description="动态创建：可用工具名列表"
    )
    max_risk: int | None = Field(
        default=None,
        description="动态创建：权限上限，默认 2"
    )
    # ── 共用 ──
    description: str = Field(
        description="交给子智能体的任务描述"
    )


class SubagentTool(BaseTool):
    """主智能体通过此工具将任务委派给子智能体。

    静态模式（查注册表）：
      subagent(subagent_type="search_helper", description="搜索资料")

    动态模式（现场创建临时助手）：
      subagent(name="tmp_searcher", system_prompt="你是搜索专家...",
               tools=["grep"], description="搜索资料")

    流程：
      1. 静态模式从 registry 取出 SubAgentSpec
      2. 动态模式现场构造 SubAgentSpec
      3. 调用 runner.run(spec, description) 异步执行
      4. 返回子智能体的最终文本结果
    """

    name = "subagent"
    description = (
        "将复杂任务委派给专门的子智能体执行。"
        "两种模式：1) subagent_type 指定注册表里的助手；"
        "2) name+system_prompt 动态创建临时助手。"
        "子智能体会独立完成子任务，返回最终结论。"
    )
    args_schema = SubagentArgs
    risk_level: int = 2
    checkpointable: bool = True

    def validate_args(self, **kwargs) -> str | None:
        subagent_type = kwargs.get("subagent_type", "").strip() if kwargs.get("subagent_type") else ""
        name = kwargs.get("name", "").strip() if kwargs.get("name") else ""
        system_prompt = kwargs.get("system_prompt", "").strip() if kwargs.get("system_prompt") else ""
        desc = kwargs.get("description", "").strip()

        if not desc:
            return "description is required and must not be empty"
        if len(desc) > 5000:
            return f"description too long ({len(desc)} chars, max 5000)"
        if not subagent_type and not (name and system_prompt):
            return "Must provide either subagent_type (static) or name+system_prompt (dynamic)"
        return None

    def execute(
        self, description: str,
        subagent_type: str | None = None,
        name: str | None = None,
        system_prompt: str | None = None,
        tools: list[str] | None = None,
        max_risk: int | None = None,
    ) -> ToolResult:
        from subagents import get_registry, get_runner, get_pool
        from subagents.events import PauseExecution
        from subagents.spec import SubAgentSpec as Spec

        registry = get_registry()
        runner = get_runner()
        pool = get_pool()

        if runner is None or pool is None:
            return ToolResult.fail(
                "Sub-agent system not initialized. Call init_subagents() first."
            )

        # 判断模式
        if subagent_type:
            try:
                spec = registry.get(subagent_type)
            except (KeyError, TypeError) as e:
                return ToolResult.fail(str(e))
        elif name and system_prompt:
            spec = Spec(
                name=name,
                description="",
                system_prompt=system_prompt,
                tools=tools or ["grep", "glob", "read_file"],
                max_risk=max_risk or 2,
            )
        else:
            return ToolResult.fail(
                "Must provide either subagent_type (static) "
                "or name+system_prompt (dynamic)"
            )

        is_dynamic = not bool(subagent_type)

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
