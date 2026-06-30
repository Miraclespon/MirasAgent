from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult


class CompactArgs(BaseModel):
    focus: str = Field(default="", description="Hint for what to keep during compaction")


class CompactTool(BaseTool):
    name = "compact"
    description = "Summarize earlier conversation to free context space. Provides a focus hint for what to keep."
    args_schema = CompactArgs

    def execute(self, focus: str = "") -> ToolResult:
        return ToolResult.success("[Compacted]")
