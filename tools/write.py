from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult
from .utils import safe_path


class WriteArgs(BaseModel):
    path: str = Field(description="File path to write to (must use relative path, e.g., src/main.py)")
    content: str = Field(description="Content to write to the file")


class WriteTool(BaseTool):
    name = "write_file"
    description = "Write content to a file."
    args_schema = WriteArgs
    risk_level: int = 2
    checkpointable: bool = True

    def validate_args(self, **kwargs) -> str | None:
        path = kwargs.get("path", "").strip()
        if not path:
            return "path is required"
        try:
            safe_path(path)
        except ValueError as e:
            return str(e)
        return None

    def before_execute(self, **kwargs) -> "ToolResult | None":
        ret = super().before_execute(**kwargs)
        if ret:
            return ret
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
