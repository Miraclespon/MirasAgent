import re
import glob as g
from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult
from .utils import truncate_head
from config import WORKDIR


class GrepArgs(BaseModel):
    pattern: str = Field(description="Regex pattern to search for")
    glob_filter: str = Field(default="**/*.py", description="Glob to narrow file scope")
    max_results: int = Field(default=50, description="Max number of matches to return")


class GrepTool(BaseTool):
    name = "grep"
    description = "Search for a regex pattern in files. Use glob_filter to narrow scope."
    args_schema = GrepArgs
    risk_level: int = 1

    def execute(self, pattern: str, glob_filter: str = "**/*.py", max_results: int = 50) -> ToolResult:
        try:
            regex = re.compile(pattern, re.IGNORECASE)
            hits: list[str] = []
            files = g.glob(glob_filter, root_dir=WORKDIR, recursive=True)
            for f in files:
                p = WORKDIR / f
                if not p.resolve().is_relative_to(WORKDIR) or p.is_dir():
                    continue
                try:
                    for i, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                        if regex.search(line):
                            hits.append(f"{f}:{i}: {line.strip()[:200]}")
                            if len(hits) >= max_results:
                                break
                except OSError:
                    continue
                if len(hits) >= max_results:
                    break
            out = "\n".join(hits) if hits else "(no matches)"
            truncated, info = truncate_head(out)
            return ToolResult.success(truncated, **info)
        except re.error as e:
            return ToolResult.fail(f"Error: invalid regex — {e}")
