"""Tools package — each tool is a BaseTool subclass in its own file.

Exports:
    ToolManager  — singleton for tool registration and execution
    BaseTool     — abstract base class
    ToolResult   — standardized result type
    TOOLS        — [backward compat] Anthropic-compatible tool schemas list
    TOOL_HANDLERS — [backward compat] name -> BaseTool instance dict
"""

from .config import _SUB_TOOL_NAMES
from .base import BaseTool, ToolResult
from .manager import ToolManager

from .bash import BashTool
from .read import ReadTool
from .write import WriteTool
from .move import MoveTool
from .edit import EditTool
from .glob import GlobTool
from .grep import GrepTool
from .todo_write import TodoWriteTool
from .load_skill import LoadSkillTool
from .compact import CompactTool
from .subagent import SubagentTool
from .resolve_event import ResolveEventTool
from .connect_mcp import ConnectMcpTool
from .disconnect_mcp import DisconnectMcpTool
from .task import (
    CreateTaskTool, ListTasksTool, GetTaskTool, ClaimTaskTool, CompleteTaskTool,
    ReleaseTaskTool, UpdateTaskTool, DeleteTaskTool,
)
from .rollback import RollbackTool
from .remove_file import RemoveFileTool
from .show_audit import ShowAuditTool
from .multi_agent import (
    SpawnTeammateTool, RequestShutdownTool, ListTeammatesTool,
    SendMessageTool, ReleaseRequestTool, ReviewPlanTool,
    SubmitPlanTool, SubmitResultTool,
)


"""
    "SpawnTeammateTool", "RequestShutdownTool", "ListTeammatesTool",
    "SendMessageTool", "ReleaseRequestTool", "ReviewPlanTool",
    "SubmitPlanTool", "SubmitResultTool",
"""
__all__ = [
    "BaseTool", "ToolResult", "ToolManager",
    "BashTool", "ReadTool", "WriteTool", "MoveTool", "EditTool", "GlobTool", "GrepTool",
    "TodoWriteTool", "LoadSkillTool", "CompactTool", "SubagentTool", "ResolveEventTool",
    "CreateTaskTool", "ListTasksTool", "GetTaskTool", "ClaimTaskTool", "CompleteTaskTool",
    "ReleaseTaskTool", "UpdateTaskTool", "DeleteTaskTool",

    "RollbackTool", "RemoveFileTool", "ShowAuditTool",
    "ConnectMcpTool", "DisconnectMcpTool",
    "TOOLS", "TOOL_HANDLERS",
]


def _build_compat() -> tuple[list[dict], dict[str, BaseTool]]:
    """Initialize ToolManager and build backward-compatible TOOLS / TOOL_HANDLERS."""
    mgr = ToolManager()
    mgr._auto_discover()
    # 初始化 MCP 工具注册表
    from tools.mcp.registry import get_mcp_registry
    mcp_registry = get_mcp_registry()
    mgr.set_mcp_registry(mcp_registry)
    tools = mgr.get_all_schemas()
    handlers = mgr.get_all_handlers()
    return tools, handlers


TOOLS, TOOL_HANDLERS = _build_compat()
