"""DisconnectMCP tool — 断开 MCP Server 连接，移除其工具。"""

from pydantic import BaseModel, Field

from tools.base import BaseTool, ToolResult


class DisconnectMcpArgs(BaseModel):
    name: str = Field(description="要断开的 Server 名称")


class DisconnectMcpTool(BaseTool):
    name = "disconnect_mcp"
    description = "断开 MCP Server 连接，移除其所有工具。"
    args_schema = DisconnectMcpArgs
    risk_level = 2
    checkpointable = False

    def validate_args(self, **kwargs) -> str | None:
        if not kwargs.get("name", "").strip():
            return "name is required"
        return None

    def execute(self, name: str) -> ToolResult:
        from tools.mcp.registry import get_mcp_registry

        registry = get_mcp_registry()
        try:
            removed = registry.disconnect(name)
            return ToolResult.success(
                f"Disconnected from '{name}'. Removed {len(removed)} tools:\n"
                + "\n".join(f"  - {r}" for r in removed)
            )
        except KeyError as e:
            return ToolResult.fail(str(e))
