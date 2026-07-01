"""Hooks system — observer (fire-and-forget) and interceptor (can block) callbacks."""

from hooks.event import Event
from hooks.registry import HookRegistry

# Singleton
registry = HookRegistry()


def load_defaults():
    """Register all built-in hooks."""
    from hooks.observers.llm_logger import register as reg_llm
    from hooks.observers.tool_logger import register as reg_tool
    from hooks.interceptors.permission_bridge import register as reg_perm
    from hooks.interceptors.stop_inject import register as reg_stop
    reg_llm(registry)
    reg_tool(registry)
    reg_perm(registry)
    reg_stop(registry)


__all__ = ["Event", "HookRegistry", "registry", "load_defaults"]
