from collections.abc import Callable
from .event import Event


class HookRegistry:
    """观察型和拦截型分离的 hooks 注册中心。"""

    def __init__(self):
        # 观察型回调：全触发，返回值忽略，用于日志/统计/审计
        self._observers: dict[Event, list[tuple[int, Callable]]] = {}
        # 拦截型回调：按优先级顺序执行，任一返回非 None 即阻断
        self._interceptors: dict[Event, list[tuple[int, Callable]]] = {}

    def add_observer(self, event: Event, callback: Callable, priority: int = 0):
        """注册一个观察型回调——触发时全部执行，不关心返回值。"""
        self._observers.setdefault(event, []).append((priority, callback))
        self._observers[event].sort(key=lambda x: x[0])  # 按优先级升序，0 最先

    def add_interceptor(self, event: Event, callback: Callable, priority: int = 0):
        """注册一个拦截型回调——返回 None 放行，返回字符串则阻断。"""
        self._interceptors.setdefault(event, []).append((priority, callback))
        self._interceptors[event].sort(key=lambda x: x[0])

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
