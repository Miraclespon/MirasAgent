"""Todo management tool. Maintains a global CURRENT_TODOS list."""

import ast
import json
from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult

CURRENT_TODOS: list = []


def _normalize_todos(todos):
    if isinstance(todos, str):
        try:
            todos = json.loads(todos)
        except json.JSONDecodeError:
            try:
                todos = ast.literal_eval(todos)
            except (SyntaxError, ValueError):
                return None, "Error: todos must be a list or JSON array string"
    if not isinstance(todos, list):
        return None, "Error: todos must be a list"
    for i, t in enumerate(todos):
        if not isinstance(t, dict):
            return None, f"Error: todos[{i}] must be an object"
        if "content" not in t or "status" not in t:
            return None, f"Error: todos[{i}] missing 'content' or 'status'"
        if t["status"] not in ("pending", "in_progress", "completed"):
            return None, f"Error: todos[{i}] has invalid status '{t['status']}'"
    return todos, None


class TodoWriteArgs(BaseModel):
    todos: list = Field(description="List of todo items: [{content, status}] where status is pending/in_progress/completed")


class TodoWriteTool(BaseTool):
    name = "todo_write"
    description = "Create and manage a task list. Each item: {content, status} where status is pending/in_progress/completed."
    args_schema = TodoWriteArgs
    risk_level: int = 2

    def execute(self, todos: list) -> ToolResult:
        global CURRENT_TODOS
        normalized, error = _normalize_todos(todos)
        if error:
            return ToolResult.fail(error)
        CURRENT_TODOS = normalized
        lines = ["\n\033[33m## Current Tasks\033[0m"]
        icons = {"pending": " ", "in_progress": "\033[36m>\033[0m", "completed": "\033[32m✓\033[0m"}
        for t in CURRENT_TODOS:
            lines.append(f"  [{icons[t['status']]}] {t['content']}")
        print("\n".join(lines))
        return ToolResult.success(f"Updated {len(CURRENT_TODOS)} tasks")
