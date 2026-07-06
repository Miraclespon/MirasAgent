import subprocess
from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult
from config import WORKDIR


class BashArgs(BaseModel):
    command: str = Field(description="The shell command to run")
    run_in_background: bool = Field(default=False, description="Run this command as a background task. Use for long-running operations.")


class BashTool(BaseTool):
    name = "bash"
    description = "Run a shell command."
    args_schema = BashArgs
    risk_level: int = 3

    def validate_args(self, **kwargs) -> str | None:
        cmd = (kwargs.get("command") or "").strip()
        if not cmd:
            return "command is required and must not be empty"
        if len(cmd) > 10000:
            return f"command too long ({len(cmd)} chars, max 10000)"
        return None

    def execute(self, command: str, run_in_background: bool = False) -> ToolResult:
        try:
            r = subprocess.run(
                command, shell=True, cwd=WORKDIR,
                capture_output=True, text=True, timeout=120,
                encoding="utf-8", errors="replace",
            )
            out = (r.stdout + r.stderr).strip()
            out = out[:50000] if out else "(no output)"
            return ToolResult.success(out)
        except subprocess.TimeoutExpired:
            return ToolResult.fail("Error: Timeout (120s)")
