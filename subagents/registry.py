"""SubAgentRegistry — 子智能体注册表，启动时注册，运行时查询。"""

from subagents.spec import SubAgentSpec


class SubAgentRegistry:
    """子智能体注册表。职责极窄：注册、查找、为 LLM 列清单。"""

    def __init__(self):
        self._specs: dict[str, SubAgentSpec] = {}

    def register(self, spec: SubAgentSpec) -> None:
        """注册一个子智能体，name 重复时报错。"""
        if spec.name in self._specs:
            raise ValueError(
                f"Sub-agent name '{spec.name}' already registered. "
                f"Existing: {list(self._specs.keys())}"
            )
        self._specs[spec.name] = spec

    def get(self, name: str) -> SubAgentSpec:
        """按 name 查找子智能体。找不到抛 KeyError。"""
        if name not in self._specs:
            raise KeyError(
                f"Sub-agent '{name}' not found. "
                f"Available: {list(self._specs.keys())}"
            )
        return self._specs[name]

    def list_for_llm(self) -> list[dict]:
        """返回所有子智能体的 {name, description} 列表，
        供 prompt section 注入系统提示词，让 LLM 知道有哪些助手可用。"""
        return [
            {"name": s.name, "description": s.description}
            for s in self._specs.values()
        ]

    def __len__(self) -> int:
        return len(self._specs)
