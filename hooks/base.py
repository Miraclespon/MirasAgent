"""Base class for all hooks."""

from abc import ABC, abstractmethod
from collections.abc import Callable
from enum import Enum

from hooks.event import Event


class HookType(Enum):
    OBSERVER = "observer"
    INTERCEPTOR = "interceptor"


class BaseHook(ABC):
    """Hook 基类。子类只需声明 hook_type、priority、events()。"""

    hook_type: HookType = HookType.OBSERVER
    priority: int = 0

    @abstractmethod
    def events(self) -> dict[Event, Callable]:
        """返回 {Event: handler_method} 映射，注册时由 HookRegistry 自动路由。"""
        ...
