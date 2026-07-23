"""Hooks system — observer (fire-and-forget) and interceptor (can block) callbacks."""

from hooks.event import Event
from hooks.registry import HookRegistry

# Singleton
hooks_registry = HookRegistry()


def load_defaults():
    """Register all built-in hooks."""
    from hooks.observers.llm_logger import LlmLoggerHook
    from hooks.observers.tool_logger import ToolLoggerHook
    from hooks.interceptors.permission_bridge import PermissionHook
    from hooks.interceptors.stop_inject import StopInjectHook

    for hook_cls in [LlmLoggerHook, ToolLoggerHook, PermissionHook, StopInjectHook]:
        hook_cls().register(hooks_registry)


__all__ = ["Event", "HookRegistry", "hooks_registry", "load_defaults"]
