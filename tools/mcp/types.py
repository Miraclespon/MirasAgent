"""MCP 类型定义。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class McpToolDef:
    """单个 MCP 工具的定义，来自 tools/list 响应。"""
    name: str                          # 工具原名
    description: str = ""              # 描述
    input_schema: dict = field(default_factory=dict)  # JSON Schema
    server_name: str = ""              # 所属 server 名
    normalized_name: str = ""          # mcp__server__tool 全名
