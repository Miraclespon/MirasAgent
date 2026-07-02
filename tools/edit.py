from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult
from .utils import safe_path


class EditArgs(BaseModel):
    path: str = Field(description="File path to edit (relative to workspace)")
    old_text: str = Field(description="Exact text to find and replace")
    new_text: str = Field(description="Text to replace with")


class EditTool(BaseTool):
    name = "edit_file"
    description = "Replace exact text in a file once."
    args_schema = EditArgs
    risk_level: int = 2
    checkpointable: bool = True

    def before_execute(self, **kwargs) -> "ToolResult | None":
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
