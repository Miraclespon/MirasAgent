"""SubAgentSpec — 子智能体的身份定义数据结构。"""

from dataclasses import dataclass, field


@dataclass
class SubAgentSpec:
    """子智能体定义。

    通过 role 字段可快速指定预设角色，自动补齐 tools / system_prompt / max_risk。
    不传 role 时保持现有行为（全手动）。
    显式传的字段始终覆盖 role 预设。
    """

    name: str
    description: str
    system_prompt: str = ""
    tools: list[str] = field(default_factory=list)
    model: str | None = None
    max_risk: int = 2
    role: str | None = None     # 可选，analyst/planner/executor/reviewer

    def __post_init__(self):
        if not self.role:
            return
        from subagents.roles import get_role_preset
        preset = get_role_preset(self.role)
        if preset is None:
            raise ValueError(
                f"Unknown role '{self.role}'. "
                f"Available: analyst, planner, executor, reviewer"
            )
        if not self.system_prompt:
            self.system_prompt = preset["system_prompt"].format(
                name=self.name, description=self.description,
            )
        if not self.tools:
            self.tools = preset["tools"]
        # max_risk: 默认值 2 时用预设覆盖，用户传非 2 值保留
        if self.max_risk == 2:
            self.max_risk = preset["max_risk"]
