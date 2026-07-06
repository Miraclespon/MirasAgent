"""McpClient — 管理单个 MCP Server 的连接、发现、调用。"""

from __future__ import annotations

import json as _json
import uuid

from tools.mcp.transport import McpTransport
from tools.mcp.types import McpToolDef


class McpClient:
    """单个 MCP Server 的客户端，管理连接、工具发现、工具调用。"""

    def __init__(self, name: str, transport: McpTransport):
        self.name = name
        self._transport = transport
        self.tools: dict[str, McpToolDef] = {}
        self._connected = False

    def connect(self) -> list[McpToolDef]:
        """建立连接 → tools/list → 缓存工具定义 → 返回工具列表。"""
        if self._connected:
            return list(self.tools.values())

        init_resp = self._send_request("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "miracle-agent", "version": "0.1.0"},
        })
        if "error" in init_resp:
            raise ConnectionError(f"initialize failed: {init_resp['error']}")

        list_resp = self._send_request("tools/list", {})
        if "error" in list_resp:
            raise ConnectionError(f"tools/list failed: {list_resp['error']}")

        tools = list_resp.get("result", {}).get("tools", [])
        for tool in tools:
            original_name = tool["name"]
            normalized = f"mcp__{self.name}__{original_name}"
            self.tools[original_name] = McpToolDef(
                name=original_name,
                description=tool.get("description", ""),
                input_schema=tool.get("inputSchema", {}),
                server_name=self.name,
                normalized_name=normalized,
            )

        self._connected = True
        return list(self.tools.values())

    def call_tool(self, tool_name: str, args: dict) -> str:
        """tools/call → 返回结果字符串。"""
        resp = self._send_request("tools/call", {
            "name": tool_name,
            "arguments": args,
        })
        if "error" in resp:
            return f"MCP error: {resp['error'].get('message', str(resp['error']))}"

        content = resp.get("result", {}).get("content", [])
        if isinstance(content, list):
            return "\n".join(
                item.get("text", str(item)) for item in content
                if isinstance(item, dict)
            )
        return str(content)

    def disconnect(self) -> None:
        """关闭连接。"""
        self._transport.close()
        self._connected = False
        self.tools.clear()

    def _send_request(self, method: str, params: dict) -> dict:
        request = {
            "jsonrpc": "2.0",
            "id": uuid.uuid4().hex[:8],
            "method": method,
            "params": params,
        }
        return self._transport.send(request)
