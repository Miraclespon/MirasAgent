"""Base classes for the tools system."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel


class ToolResult:
    """Standardized tool execution result."""

    def __init__(self, status: str, result: Any = "", ext_data: dict | None = None):
        self.status = status
        self.result = result
        self.ext_data = ext_data or {}

    def __repr__(self) -> str:
        return f"ToolResult({self.status}, result={str(self.result)[:80]!r})"

    @staticmethod
    def success(result: Any, **ext_data) -> "ToolResult":
        return ToolResult("success", result, ext_data)

    @staticmethod
    def fail(message: str, **ext_data) -> "ToolResult":
        return ToolResult("error", message, ext_data)


class BaseTool(ABC):
    """Abstract base for all tools.

    Subclasses must define: name, description, args_schema, execute().
    Lifecycle: on_create -> before_execute -> execute -> after_execute -> close.
    """

    name: str = ""
    description: str = ""
    args_schema: type[BaseModel] | None = None

    # ── Permission & checkpoint ──
    risk_level: int = 4           # 工具基础风险等级, 1-4, 默认最高
    checkpointable: bool = False  # 是否需要执行前文件快照

    # ── Lifecycle hooks ──

    def on_create(self) -> None:
        """Called immediately after instantiation."""
        pass

    def validate_args(self, **kwargs) -> str | None:
        """Validate parameter legality. Return None=pass, str=error message (fed back to LLM)."""
        return None

    def before_execute(self, **kwargs) -> ToolResult | None:
        """Called before execute(). Validate args + checkpoint. Return ToolResult to short-circuit."""
        err = self.validate_args(**kwargs)
        if err:
            return ToolResult.fail(f"Invalid args: {err}. Please fix and retry.")
        return None

    @abstractmethod
    def execute(self, **kwargs) -> ToolResult:
        """Core tool logic. Subclasses MUST implement."""
        ...

    def after_execute(self, result: ToolResult) -> None:
        """Called after execute() returns. For logging, truncation, stats."""
        pass

    def close(self) -> None:
        """Release resources. Called when agent loop exits."""
        pass

    # ── Schema ──

    def get_json_schema(self) -> dict:
        """Return Anthropic-compatible tool definition."""
        raw = self.args_schema.model_json_schema() if self.args_schema else {}
        # Strip Pydantic metadata fields
        for key in ("title", "additionalProperties"):
            raw.pop(key, None)
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": raw,
        }
