"""权限检查拦截器 — 桥接到独立 permission.py 模块。"""

from hooks.event import Event
from hooks.registry import HookRegistry
from permission import check_permission


def permission_hook(**kwargs) -> str | None:
    block = kwargs.get("block")
    if block is None:
        return None
    allowed = check_permission(block)
    return None if allowed else f"Permission denied: {block.name}"


def register(reg: HookRegistry):
    reg.add_interceptor(Event.PRE_TOOL_USE, permission_hook, priority=100)
