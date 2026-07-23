"""Base class for all hooks."""

from abc import ABC, abstractmethod
from collections.abc import Callable
from enum import Enum

from hooks import Event
from hooks.registry import HookRegistry

class HookType(Enum):
    OBSERVER = "observer"
    INTERCEPTOR = "interceptor"


class BaseHook(ABC):
    """Hook 基类。子类只需声明 hook_type、priority、events()。"""

    hook_type: HookType = HookType.OBSERVER
    priority: int = 0

    @abstractmethod
    def events(self) -> dict[Event, Callable]:
        """返回 {Event: handler_method} 映射。"""
        ...

    def register(self, reg: HookRegistry) -> None:
        """根据 hook_type 自动路由到 add_observer 或 add_interceptor。"""
        for event, handler in self.events().items():
            if self.hook_type == HookType.INTERCEPTOR:
                reg.add_interceptor(event, handler, self.priority)
            else:
                reg.add_observer(event, handler, self.priority)
