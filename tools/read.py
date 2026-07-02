from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult
from .utils import safe_path, truncate_head


class ReadArgs(BaseModel):
    path: str = Field(description="File path to read (relative to workspace)")
    limit: int = Field(default=0, description="Read only first N lines. 0 = read all.")


class ReadTool(BaseTool):
    name = "read_file"
    description = "Read file contents. Set limit to read only first N lines (0 = all)."
    args_schema = ReadArgs
    risk_level: int = 1

    def execute(self, path: str, limit: int = 0) -> ToolResult:
        try:
            lines = safe_path(path).read_text(encoding="utf-8").splitlines()
            if limit and limit < len(lines):
                lines = lines[:limit]
                lines.append(f"... ({len(lines) - limit} more lines — original file has more)")
            text = "\n".join(lines)
            truncated, info = truncate_head(text)
            return ToolResult.success(truncated, **info)
        except Exception as e:
            return ToolResult.fail(f"Error: {e}")
