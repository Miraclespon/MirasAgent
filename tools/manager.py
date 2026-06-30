"""ToolManager — singleton registry for tool discovery, creation, and lifecycle."""

import threading
from .base import BaseTool, ToolResult


class ToolManager:
    """Thread-safe singleton that discovers, creates, and manages tool instances.

    Usage:
        mgr = ToolManager()
        mgr._auto_discover()
        tool = mgr.create_tool("bash")
        result = tool.execute(command="echo hi")
    """

    _instance: "ToolManager | None" = None
    _lock = threading.Lock()

    def __new__(cls) -> "ToolManager":
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self.tool_classes: dict[str, type[BaseTool]] = {}
        self._instances: dict[str, BaseTool] = {}
        self._initialized = True

    def _auto_discover(self) -> None:
        """Scan tools/__init__.py __all__ for BaseTool subclasses."""
        from tools import __all__ as tool_names
        import tools as pkg

        for name in tool_names:
            cls = getattr(pkg, name, None)
            if isinstance(cls, type) and issubclass(cls, BaseTool) and cls is not BaseTool:
                self.tool_classes[cls.name] = cls

    def create_tool(self, name: str) -> BaseTool | None:
        """Lazy-instantiate a tool by name. Returns None if not found."""
        if name in self._instances:
            return self._instances[name]

        cls = self.tool_classes.get(name)
        if cls is None:
            return None

        instance = cls()
        instance.on_create()
        self._instances[name] = instance
        return instance

    def get_tool_schema(self, name: str) -> dict | None:
        """Get Anthropic-compatible schema for a single tool."""
        tool = self.create_tool(name)
        return tool.get_json_schema() if tool else None

    def get_all_schemas(self) -> list[dict]:
        """Get Anthropic-compatible tool schemas for all registered tools."""
        schemas = []
        for name in self.tool_classes:
            tool = self.create_tool(name)
            if tool:
                schemas.append(tool.get_json_schema())
        return schemas

    def get_all_handlers(self) -> dict[str, BaseTool]:
        """Get name -> BaseTool instance dict for all registered tools."""
        handlers = {}
        for name in self.tool_classes:
            tool = self.create_tool(name)
            if tool:
                handlers[name] = tool
        return handlers

    def close_all(self) -> None:
        """Call close() on every tool instance."""
        for tool in self._instances.values():
            try:
                tool.close()
            except Exception:
                pass
        self._instances.clear()

    def execute_tool(self, name: str, **kwargs) -> ToolResult:
        """Full lifecycle execution: before -> execute -> after.
        Used as the canonical entry point for tool calls."""
        tool = self.create_tool(name)
        if tool is None:
            return ToolResult.fail(f"Unknown tool: {name}")

        # before_execute may short-circuit
        short = tool.before_execute(**kwargs)
        if short is not None:
            return short

        result = tool.execute(**kwargs)
        tool.after_execute(result)
        return result
