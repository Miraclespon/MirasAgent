import glob as g
from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult
from .utils import truncate_head
from config import WORKDIR


class GlobArgs(BaseModel):
    pattern: str = Field(description="Glob pattern to match files (e.g., '**/*.py')")


class GlobTool(BaseTool):
    name = "glob"
    description = "Find files matching a glob pattern."
    args_schema = GlobArgs
    risk_level: int = 1

    def execute(self, pattern: str) -> ToolResult:
        try:
            results = []
            for match in g.glob(pattern, root_dir=WORKDIR):
                if (WORKDIR / match).resolve().is_relative_to(WORKDIR):
                    results.append(match)
            out = "\n".join(results) if results else "(no matches)"
            truncated, info = truncate_head(out)
            return ToolResult.success(truncated, **info)
        except Exception as e:
            return ToolResult.fail(f"Error: {e}")
