"""Base class for all hooks."""

from abc import ABC, abstractmethod

from hooks.registry import HookRegistry


class BaseHook(ABC):
    """Hook 基类。子类覆盖 register() 将事件处理器注入注册表。"""

    # 优先级，越小越先执行
    priority: int = 0

    @abstractmethod
    def register(self, reg: HookRegistry) -> None:
        ...
