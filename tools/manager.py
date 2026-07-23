"""ToolManager — singleton registry for tool discovery, creation, and lifecycle."""

import threading
from .base import BaseTool, ToolResult
from .mcp import McpToolRegistry


class ToolManager:
    """线程安全的单例类，负责管理tools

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

    def set_mcp_registry(self, registry:McpToolRegistry) -> None:
        """注入 MCP 工具注册表，使 create_tool 能查到 MCP 工具。"""
        self._mcp_registry = registry

    def _auto_discover(self) -> None:
        """Scan tools/__init__.py __all__ for BaseTool subclasses."""
        from tools import __all__ as tool_names
        import tools as pkg

        for name in tool_names:
            cls = getattr(pkg, name, None)
            if isinstance(cls, type) and issubclass(cls, BaseTool) and cls is not BaseTool:
                self.tool_classes[cls.name] = cls

    def create_tool(self, name: str) -> BaseTool | None:
        """根据tools名称进行懒加载，遇到新的function calling就动态创建对应的Tool对象"""

        # 如果以前创建过，就直接返回
        if name in self._instances:
            return self._instances[name]

        # 从本地工具类中获取对应的类
        cls = self.tool_classes.get(name)

        # 如果本地没有，就从MCP工具类中获取
        if cls is None:
            # 安全地访问 self._mcp_registry
            mcp_registry = getattr(self, '_mcp_registry', None)
            if mcp_registry:
                wrapper = mcp_registry.get_tool(name)
                if wrapper:
                    self._instances[name] = wrapper
                    return wrapper
            return None

        instance = cls()
        instance.on_create()
        self._instances[name] = instance
        return instance

    def get_tool_schema(self, name: str) -> dict | None:
        """Get Anthropic-compatible schema for a single tool."""
        # First try local tool classes
        cls = self.tool_classes.get(name)
        if cls is not None:
            tool = self.create_tool(name)
            return tool.get_json_schema() if tool else None

        # Fallback to MCP registry (avoid double create_tool call for MCP tools)
        mcp_registry = getattr(self, '_mcp_registry', None)
        if mcp_registry:
            wrapper = mcp_registry.get_tool(name)
            if wrapper:
                return {
                    "name": wrapper.name,
                    "description": wrapper.description,
                    "input_schema": wrapper.args_schema.model_json_schema()
                    if wrapper.args_schema else {"type": "object", "properties": {}},
                }
        return None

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

    def execute_tool(self, tool_name: str, **kwargs) -> ToolResult:
        """Full lifecycle execution: before -> execute -> after.
        Used as the canonical entry point for tool calls."""
        tool = self.create_tool(tool_name)
        if tool is None:
            return ToolResult.fail(f"Unknown tool: {tool_name}")

        #  1.执行before
        short = tool.before_execute(**kwargs)
        if short is not None:
            return short
        #  2.正式执行tool
        result = tool.execute(**kwargs)
        #  3.执行after
        tool.after_execute(result)
        return result
