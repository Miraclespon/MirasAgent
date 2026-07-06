from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult
from .utils import safe_path


class EditArgs(BaseModel):
    path: str = Field(description="File path to edit (must use relative path, e.g., src/main.py)")
    old_text: str = Field(description="Exact text to find and replace")
    new_text: str = Field(description="Text to replace with")


class EditTool(BaseTool):
    name = "edit_file"
    description = "Replace exact text in a file once."
    args_schema = EditArgs
    risk_level: int = 2
    checkpointable: bool = True

    def validate_args(self, **kwargs) -> str | None:
        path = kwargs.get("path", "").strip()
        if not path:
            return "path is required"
        if not kwargs.get("old_text"):
            return "old_text is required and must not be empty"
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

    def execute(self, path: str, old_text: str, new_text: str) -> ToolResult:
        try:
            file_path = safe_path(path)
            text = file_path.read_text(encoding="utf-8")
            if old_text not in text:
                return ToolResult.fail(f"Error: text not found in {path}")
            file_path.write_text(text.replace(old_text, new_text, 1), encoding="utf-8")
            return ToolResult.success(f"Edited {path}")
        except Exception as e:
            return ToolResult.fail(f"Error: {e}")
