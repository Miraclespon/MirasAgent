from collections.abc import Callable

from .base import HookType
from .event import Event


class HookRegistry:
    """观察型和拦截型分离的 hooks 注册中心。"""

    def __init__(self):
        self._observers: dict[Event, list[tuple[int, Callable]]] = {}
        self._interceptors: dict[Event, list[tuple[int, Callable]]] = {}

    # ── 细粒度注册 ──
    def _add_observer(self, event: Event, callback: Callable, priority: int = 0):
        """注册一个观察型回调——触发时全部执行，不关心返回值。"""
        self._observers.setdefault(event, []).append((priority, callback))
        self._observers[event].sort(key=lambda x: x[0])

    def _add_interceptor(self, event: Event, callback: Callable, priority: int = 0):
        """注册一个拦截型回调——返回 None 放行，返回字符串则阻断。"""
        self._interceptors.setdefault(event, []).append((priority, callback))
        self._interceptors[event].sort(key=lambda x: x[0])

    # ── 批量注册（含 hook_type 字段的实例自动路由）──
    def register(self, hook) -> None:
        """根据 hook.hook_type 自动路由所有事件处理器。"""
        if hook.hook_type == HookType.OBSERVER:
            self._add_observer(hook.events(), hook.handle)
        elif hook.hook_type == HookType.INTERCEPTOR:
            self._add_interceptor(hook.events(), hook.handle)
        else:
            raise ValueError(f"Invalid hook type: {hook.hook_type}")

    def observe(self, event: Event, **kwargs):
        """按优先级顺序触发所有观察着。回调在内部做日志/统计等副作用。"""
        for _, cb in self._observers.get(event, []):
            cb(**kwargs)

    def intercept(self, event: Event, **kwargs) -> str | None:
        """按优先级顺序触发拦截者。任一返回非 None 则立即阻断，返回该字符串。"""
        for _, cb in self._interceptors.get(event, []):
            result = cb(**kwargs)
            if result is not None:
                return str(result)
        return None
