"""McpToolRegistry — 管理多个 MCP 连接，聚合外部工具。"""

from __future__ import annotations

import re

from tools.mcp.client import McpClient
from tools.mcp.transport import McpTransport
from tools.mcp.types import McpToolDef
from tools.mcp.wrapper import McpToolWrapper


def normalize_mcp_name(name: str) -> str:
    """规范化 MCP 名称：非 [a-zA-Z0-9_-] 字符替换为 _。"""
    return re.sub(r'[^a-zA-Z0-9_-]', '_', name)


class McpToolRegistry:
    """管理所有 MCP 连接，聚合外部工具。"""

    def __init__(self):
        self._clients: dict[str, McpClient] = {}
        self._wrappers: dict[str, McpToolWrapper] = {}

    def connect(
        self, name: str, transport: McpTransport,
        display_name: str | None = None,
    ) -> list[str]:
        """建立连接 → 发现工具 → 创建 wrapper → 返回注册的工具全名列表。"""
        server_name = normalize_mcp_name(display_name or name)

        if server_name in self._clients:
            raise ValueError(f"MCP server '{server_name}' already connected")

        client = McpClient(server_name, transport)
        tools = client.connect()

        registered = []
        for tool_def in tools:
            wrapper = McpToolWrapper(tool_def, client)
            self._wrappers[wrapper.name] = wrapper
            registered.append(wrapper.name)

        self._clients[server_name] = client
        return registered

    def disconnect(self, name: str) -> list[str]:
        """断开连接 → 移除所有 wrapper。"""
        client = self._clients.pop(normalize_mcp_name(name), None)
        if client is None:
            raise KeyError(f"MCP server '{name}' not found")

        removed = []
        for wrapper_name, wrapper in list(self._wrappers.items()):
            if wrapper._client is client:
                del self._wrappers[wrapper_name]
                removed.append(wrapper_name)

        client.disconnect()
        return removed

    def get_tool(self, full_name: str) -> McpToolWrapper | None:
        """按 mcp__server__tool 全名查找。"""
        return self._wrappers.get(full_name)

    def get_tool_schemas(self) -> list[dict]:
        """获取所有 MCP 工具的 Anthropic 兼容 schema。"""
        schemas = []
        for name, wrapper in self._wrappers.items():
            try:
                schemas.append({
                    "name": wrapper.name,
                    "description": wrapper.description,
                    "input_schema": wrapper.args_schema.model_json_schema()
                    if wrapper.args_schema else {"type": "object", "properties": {}},
                })
            except Exception:
                pass
        return schemas

    @property
    def server_names(self) -> list[str]:
        return list(self._clients.keys())


# 全局单例
_registry: McpToolRegistry | None = None


def get_mcp_registry() -> McpToolRegistry:
    global _registry
    if _registry is None:
        _registry = McpToolRegistry()
    return _registry
