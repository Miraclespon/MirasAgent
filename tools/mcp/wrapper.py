"""McpToolWrapper — 将 MCP 工具包装为 BaseTool 兼容接口。"""

from __future__ import annotations

from pydantic import BaseModel, create_model

from tools.base import BaseTool, ToolResult
from tools.mcp.types import McpToolDef
from tools.mcp.client import McpClient


def _infer_risk(tool_def: McpToolDef) -> int:
    """从工具名称和描述推断风险等级。"""
    text = f"{tool_def.name} {tool_def.description}".lower()
    if any(w in text for w in ("delete", "destroy", "remove", "drop", "rm")):
        return 4
    if any(w in text for w in ("write", "create", "update", "deploy", "push", "execute")):
        return 3
    if any(w in text for w in ("read", "list", "search", "get", "query", "find")):
        return 1
    return 2


def _build_args_model(schema: dict) -> type[BaseModel]:
    """从 JSON Schema 构建 Pydantic 模型。"""
    fields = {}
    properties = schema.get("properties", {})
    required = schema.get("required", [])

    for prop_name, prop_schema in properties.items():
        prop_type = prop_schema.get("type", "string")
        description = prop_schema.get("description", "")

        python_type = str
        if prop_type == "integer":
            python_type = int
        elif prop_type == "number":
            python_type = float
        elif prop_type == "boolean":
            python_type = bool
        elif prop_type == "array":
            python_type = list
        elif prop_type == "object":
            python_type = dict

        if prop_name in required:
            fields[prop_name] = (python_type, ...)
        else:
            fields[prop_name] = (python_type, None)

        if description:
            fields[prop_name] = (fields[prop_name][0], fields[prop_name][1])

    return create_model("McpArgs", **fields) if fields else BaseModel


class McpToolWrapper(BaseTool):
    """将 MCP 工具适配为 BaseTool，使 ToolManager 能直接管理。"""

    def __init__(self, tool_def: McpToolDef, client: McpClient):
        self.name = tool_def.normalized_name
        self.description = tool_def.description
        self.args_schema = _build_args_model(tool_def.input_schema)
        self.risk_level = _infer_risk(tool_def)
        self.checkpointable = False
        self._tool_def = tool_def
        self._client = client

    def execute(self, **kwargs) -> ToolResult:
        """调用 MCP 工具，返回 ToolResult。"""
        try:
            result = self._client.call_tool(self._tool_def.name, kwargs)
            return ToolResult.success(result)
        except Exception as e:
            return ToolResult.fail(f"MCP tool '{self.name}' error: {e}")
