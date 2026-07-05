import asyncio

"""Sub-agents package — 字典配置 + subagent 工具分派 + 异步并发执行。

Usage:
    from subagents import init_subagents, SubAgentSpec, get_registry, get_runner

    specs = [
        SubAgentSpec(
            name="search_helper",
            description="用于联网搜索公开资料，整理搜索结果",
            system_prompt="你是一个搜索助手...",
            tools=["bash", "grep", "glob", "read"],
        ),
    ]
    init_subagents(specs)
"""

from subagents.spec import SubAgentSpec
from subagents.registry import SubAgentRegistry
from subagents.runner import SubAgentRunner
from subagents.pool import SubAgentPool, SubAgentHandle, SubAgentStatus, idle_loop

_registry: SubAgentRegistry | None = None
_runner: SubAgentRunner | None = None
_pool: SubAgentPool | None = None


def init_subagents(specs: list[SubAgentSpec]) -> None:
    """初始化子智能体系统。启动时调用一次。

    创建 registry 并注册所有 specs，创建 runner 实例，
    启动静态池中所有子智能体的 idle loop。
    """
    global _registry, _runner, _pool
    _registry = SubAgentRegistry()
    for spec in specs:
        _registry.register(spec)
    _runner = SubAgentRunner()
    _pool = SubAgentPool()
    # 静态池：启动所有注册的子智能体
    import threading
    for spec in specs:
        handle = _pool.launch(spec, _runner, dynamic=False)
        t = threading.Thread(
            target=lambda h=handle: asyncio.run(
                idle_loop(h, _runner, _pool)
            ),
            daemon=True, name=f"subagent-{spec.name}",
        )
        t.start()


def get_registry() -> SubAgentRegistry | None:
    """获取全局注册表。init_subagents() 前返回 None。"""
    return _registry


def get_runner() -> SubAgentRunner | None:
    """获取全局执行器。init_subagents() 前返回 None。"""
    return _runner


def get_pool() -> SubAgentPool | None:
    """获取全局池。init_subagents() 前返回 None。"""
    return _pool
