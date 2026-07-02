from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult


class CompactArgs(BaseModel):
    focus: str = Field(default="", description="Hint for what to keep during compaction")


class CompactTool(BaseTool):
    name = "compact"
    description = "Summarize earlier conversation to free context space. Provides a focus hint for what to keep."
    args_schema = CompactArgs
    risk_level: int = 2

    def execute(self, focus: str = "") -> ToolResult:
        # Return sentinel — agent_loop detects this and triggers compressor.compress(force_level="deep")
        return ToolResult.success("[COMPACT_TRIGGER]")
