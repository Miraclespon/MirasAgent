from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult
from .utils import safe_path


class WriteArgs(BaseModel):
    path: str = Field(description="File path to write to (relative to workspace)")
    content: str = Field(description="Content to write to the file")


class WriteTool(BaseTool):
    name = "write_file"
    description = "Write content to a file."
    args_schema = WriteArgs
    risk_level: int = 2
    checkpointable: bool = True

    def before_execute(self, **kwargs) -> "ToolResult | None":
        from checkpoint.manager import save_checkpoint
        path = kwargs.get("path", "")
        if path:
            save_checkpoint(path)
        return None

    def execute(self, path: str, content: str) -> ToolResult:
        try:
            file_path = safe_path(path)
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text(content, encoding="utf-8")
            return ToolResult.success(f"Wrote {len(content)} bytes to {path}")
        except Exception as e:
            return ToolResult.fail(f"Error: {e}")
