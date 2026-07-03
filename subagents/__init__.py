"""Sub-agents package — 字典配置 + subagent 工具分派 + 异步并发执行。

Usage:
    from subagents import init_subagents, SubAgentSpec, get_registry, get_runner

    specs = [
        SubAgentSpec(
            name="search_helper",
            description="用于联网搜索公开资料，整理搜索结果",
            system_prompt="你是一个搜索助手...",
            tools=["bash", "grep", "glob", "read_file"],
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
    """初始化子智能体系统。启动时调用一次。

    创建 registry 并注册所有 specs，创建 runner 实例。
    """
    global _registry, _runner
    _registry = SubAgentRegistry()
    for spec in specs:
        _registry.register(spec)
    _runner = SubAgentRunner()


def get_registry() -> SubAgentRegistry | None:
    """获取全局注册表。init_subagents() 前返回 None。"""
    return _registry


def get_runner() -> SubAgentRunner | None:
    """获取全局执行器。init_subagents() 前返回 None。"""
    return _runner
