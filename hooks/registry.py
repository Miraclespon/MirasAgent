from collections.abc import Callable
from .event import Event


class HookRegistry:
    """Hook registry with separate observer and interceptor channels.

    - Observers: fire all callbacks, return values ignored.
    - Interceptors: fire in priority order, first non-None return stops the chain.
    """

    def __init__(self):
        self._observers: dict[Event, list[tuple[int, Callable]]] = {}
        self._interceptors: dict[Event, list[tuple[int, Callable]]] = {}

    # ── Registration ──

    def add_observer(self, event: Event, callback: Callable, priority: int = 0):
        self._observers.setdefault(event, []).append((priority, callback))
        self._observers[event].sort(key=lambda x: x[0])

    def add_interceptor(self, event: Event, callback: Callable, priority: int = 0):
        self._interceptors.setdefault(event, []).append((priority, callback))
        self._interceptors[event].sort(key=lambda x: x[0])

    # ── Firing ──

    def observe(self, event: Event, **kwargs):
        for _, cb in self._observers.get(event, []):
            cb(**kwargs)

    def intercept(self, event: Event, **kwargs) -> str | None:
        for _, cb in self._interceptors.get(event, []):
            result = cb(**kwargs)
            if result is not None:
                return str(result)
        return None
