"""Sub-agents package — 字典配置 + subagent 工具静态/动态分派 + 异步执行。

Usage:
    from subagents import init_subagents, SubAgentSpec, get_registry, get_runner

    specs = [
        SubAgentSpec(
            name="search_helper",
            description="用于联网搜索公开资料",
            system_prompt="你是一个搜索助手...",
            tools=["grep", "glob", "read"],
        ),
    ]
    init_subagents(specs)
"""

from subagents.spec import SubAgentSpec
from subagents.registry import SubAgentRegistry
from subagents.runner import SubAgentRunner

_registry: SubAgentRegistry | None = None
_runner: SubAgentRunner | None = None


def init_subagents(specs: list[SubAgentSpec]) -> None:
    """初始化子智能体系统。注册 specs，创建 runner。"""
    global _registry, _runner
    _registry = SubAgentRegistry()
    for spec in specs:
        _registry.register(spec)
    _runner = SubAgentRunner()


def get_registry() -> SubAgentRegistry | None:
    return _registry


def get_runner() -> SubAgentRunner | None:
    return _runner
