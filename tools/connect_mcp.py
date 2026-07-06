"""ConnectMCP tool — 连接外部 MCP Server，发现并注册其工具。"""

from pydantic import BaseModel, Field

from tools.base import BaseTool, ToolResult
from tools.mcp.transport import StdioTransport, HttpTransport


class ConnectMcpArgs(BaseModel):
    name: str = Field(description="Server 显示名称")
    transport: str = Field(default="stdio", description="'stdio' 或 'http'")
    command: str = Field(default="", description="stdio: 启动命令")
    args: list[str] = Field(default_factory=list, description="stdio: 命令参数")
    url: str = Field(default="", description="http: Streamable HTTP URL")


class ConnectMcpTool(BaseTool):
    name = "connect_mcp"
    description = (
        "连接外部 MCP Server，发现其提供的工具并注册到工具池。"
        "stdio 模式：启动本地子进程通信。"
        "http 模式：连接远程 Streamable HTTP 端点。"
    )
    args_schema = ConnectMcpArgs
    risk_level = 3
    checkpointable = False

    def validate_args(self, **kwargs) -> str | None:
        transport = kwargs.get("transport", "stdio")
        if transport == "stdio" and not kwargs.get("command"):
            return "stdio transport requires 'command' parameter"
        if transport == "http" and not kwargs.get("url"):
            return "http transport requires 'url' parameter"
        return None

    def execute(self, name: str, transport: str = "stdio",
                command: str = "", args: list[str] | None = None,
                url: str = "") -> ToolResult:
        from tools.mcp.registry import get_mcp_registry

        if transport == "stdio":
            t = StdioTransport(command, args or [])
        elif transport == "http":
            t = HttpTransport(url)
        else:
            return ToolResult.fail(f"Unknown transport: {transport}")

        registry = get_mcp_registry()
        try:
            registered = registry.connect(name, t)
            return ToolResult.success(
                f"Connected to '{name}'. Discovered {len(registered)} tools:\n"
                + "\n".join(f"  - {r}" for r in registered)
            )
        except Exception as e:
            return ToolResult.fail(f"Failed to connect to '{name}': {e}")
