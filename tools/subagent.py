"""Subagent tool — 异步委派任务给子智能体，支持静态注册表 AND 动态临时创建。"""

from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult


class SubagentArgs(BaseModel):
    subagent_type: str | None = Field(
        default=None,
        description="注册表里的子智能体名称"
    )
    # ── 动态模式：role 一键配置 + 可选覆盖 ──
    role: str | None = Field(
        default=None,
        description="动态创建时的角色预设: analyst/planner/executor/reviewer。自动配置 tools/system_prompt/max_risk"
    )
    name: str | None = Field(
        default=None,
        description="动态创建：子智能体名称（role 模式下必填）"
    )
    system_prompt: str | None = Field(
        default=None,
        description="动态创建：覆盖 role 预设的 system_prompt"
    )
    tools: list[str] | None = Field(
        default=None,
        description="覆盖 role 预设的工具列表"
    )
    max_risk: int | None = Field(
        default=None,
        description="覆盖 role 预设的 max_risk"
    )
    description: str = Field(
        description="交给子智能体的任务描述"
    )


class SubagentTool(BaseTool):
    """委派任务给子智能体执行，返回最终结论。

    静态模式（已注册的子智能体）：
      subagent(subagent_type="researcher", description="研究 GIL 历史")

    动态模式（现场创建）：
      subagent(name="tmp", system_prompt="你是...",
               description="做X")
    """

    name = "subagent"
    description = (
        "委派任务给子智能体执行。"
        "静态: subagent(subagent_type=\"<name>\", description=\"...\")。"
        "动态: subagent(role=\"analyst\", name=\"...\", description=\"...\")，"
        "可选覆盖 tools/system_prompt/max_risk。"
    )
    args_schema = SubagentArgs
    risk_level: int = 2
    checkpointable: bool = True

    def validate_args(self, **kwargs) -> str | None:
        subagent_type = kwargs.get("subagent_type", "").strip() if kwargs.get("subagent_type") else ""
        name = kwargs.get("name", "").strip() if kwargs.get("name") else ""
        system_prompt = kwargs.get("system_prompt", "").strip() if kwargs.get("system_prompt") else ""
        role = kwargs.get("role", "").strip() if kwargs.get("role") else ""
        desc = kwargs.get("description", "").strip()

        if not desc:
            return "description is required"
        if len(desc) > 5000:
            return f"description too long ({len(desc)} chars, max 5000)"
        if not subagent_type and not (name and (system_prompt or role)):
            return "Must provide either subagent_type, or name+system_prompt, or name+role"
        return None

    def execute(
        self, description: str,
        subagent_type: str | None = None,
        role: str | None = None,
        name: str | None = None,
        system_prompt: str | None = None,
        tools: list[str] | None = None,
        max_risk: int | None = None,
    ) -> ToolResult:
        from subagents import get_registry, get_runner
        from subagents.events import PauseExecution
        from subagents.spec import SubAgentSpec as Spec

        registry = get_registry()
        runner = get_runner()

        if runner is None:
            return ToolResult.fail(
                "Sub-agent system not initialized."
            )

        # 模式 A：静态 — 从注册表拿预先定义好的
        if subagent_type:
            try:
                spec = registry.get(subagent_type)
            except (KeyError, TypeError) as e:
                return ToolResult.fail(str(e))
        # # 模式 B：动态 — 现场造一个新的，用完就没了
        elif name and (system_prompt or role):
            if role:
                from subagents.roles import get_role_preset
                preset = get_role_preset(role)
                if preset is None:
                    return ToolResult.fail(
                        f"Unknown role '{role}'. Available: analyst, planner, executor, reviewer"
                    )
                final_prompt = system_prompt or preset["system_prompt"].format(
                    name=name, description=description,
                )
                final_tools = tools or preset["tools"]
                final_risk = max_risk or preset["max_risk"]
            else:
                final_prompt = system_prompt
                final_tools = tools or ["grep", "glob", "read_file"]
                final_risk = max_risk or 2
            spec = Spec(
                name=name,
                description="",
                system_prompt=final_prompt,
                tools=final_tools,
                max_risk=final_risk,
            )
        else:
            return ToolResult.fail(
                "Must provide either subagent_type or name+system_prompt"
            )

        from subagents.dispatcher import dispatch
        # 启动后台线程，返回 dispatch_id
        dispatch_id = dispatch(spec, description, runner)
        return ToolResult.success(
            f"Subagent '{spec.name}' dispatched as {dispatch_id}. "
            f"Result will appear in <SubagentResult> at the start of the next turn."
        )