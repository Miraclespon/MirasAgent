"""Subagent tool — 异步委派任务给子智能体，支持静态注册表 AND 动态临时创建。"""

from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult


class SubagentArgs(BaseModel):
    # ── 静态模式：注册表里的子智能体 ──
    subagent_type: str | None = Field(
        default=None,
        description="注册表里的子智能体名称，从 <available_subagents> 列表中选择。使用已注册的子智能体"
    )
    # ── 动态模式：现场创建临时助手 ──
    name: str | None = Field(
        default=None,
        description="动态创建：临时子智能体的名称"
    )
    system_prompt: str | None = Field(
        default=None,
        description="动态创建：临时子智能体的系统提示词"
    )
    tools: list[str] | None = Field(
        default=None,
        description="可用工具名列表，默认 ['grep', 'glob', 'read_file']"
    )
    max_risk: int | None = Field(
        default=None,
        description="权限上限，默认 2"
    )
    # ── 共用 ──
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
        "静态：subagent(subagent_type=\"<name>\", description=\"...\") 使用已注册的助手。"
        "动态：subagent(name=\"...\", system_prompt=\"...\", description=\"...\") 创建临时助手。"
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
            return "description is required"
        if len(desc) > 5000:
            return f"description too long ({len(desc)} chars, max 5000)"
        if not subagent_type and not (name and system_prompt):
            return "Must provide either subagent_type or name+system_prompt"
        return None

    def execute(
        self, description: str,
        subagent_type: str | None = None,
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
                "Must provide either subagent_type or name+system_prompt"
            )

        from subagents.dispatcher import dispatch
        # 启动后台线程，返回 dispatch_id
        dispatch_id = dispatch(spec, description, runner)
        return ToolResult.success(
            f"Subagent '{spec.name}' dispatched as {dispatch_id}. "
            f"Result will appear in <SubagentResult> at the start of the next turn."
        )