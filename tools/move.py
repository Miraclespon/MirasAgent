from pathlib import Path
from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult
from .utils import safe_path


class MoveArgs(BaseModel):
    source: str = Field(description="Source file path (must use relative path)")
    dest: str = Field(description="Destination file path (must use relative path)")


class MoveTool(BaseTool):
    name = "move_file"
    description = "Move or rename a file. Both paths must be within the workspace."
    args_schema = MoveArgs
    risk_level: int = 2
    checkpointable: bool = False

    def validate_args(self, **kwargs) -> str | None:
        src = kwargs.get("source", "").strip()
        dst = kwargs.get("dest", "").strip()
        if not src:
            return "source is required"
        if not dst:
            return "dest is required"
        try:
            safe_path(src)
            safe_path(dst)
        except ValueError as e:
            return str(e)
        return None

    def execute(self, source: str, dest: str) -> ToolResult:
        try:
            src = safe_path(source)
            dst = safe_path(dest)
        except ValueError as e:
            return ToolResult.fail(str(e))

        if not src.exists():
            return ToolResult.fail(f"Source file not found: {source}")

        dst.parent.mkdir(parents=True, exist_ok=True)

        try:
            src.rename(dst)
            return ToolResult.success(f"Moved {source} → {dest}")
        except OSError as e:
            return ToolResult.fail(str(e))
