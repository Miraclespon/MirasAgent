from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult
from .config import _SUB_TOOL_NAMES


class SubagentArgs(BaseModel):
    description: str = Field(description="Task description for the subagent. Be specific about what to accomplish.")


class SubagentTool(BaseTool):
    name = "subagent"
    description = "Launch a subagent for a complex subtask. Returns only the final conclusion."
    args_schema = SubagentArgs
    risk_level: int = 3

    def execute(self, description: str) -> ToolResult:
        from .manager import ToolManager
        from subagent import run_subagent

        mgr = ToolManager()
        tool_names = _SUB_TOOL_NAMES
        subagent_handlers = {name: mgr.create_tool(name) for name in tool_names if mgr.create_tool(name)}
        schemas = [mgr.get_tool_schema(name) for name in tool_names if name in mgr.tool_classes]

        try:
            output = run_subagent(description, schemas, subagent_handlers)
            return ToolResult.success(output)
        except Exception as e:
            return ToolResult.fail(f"Error: {e}")
