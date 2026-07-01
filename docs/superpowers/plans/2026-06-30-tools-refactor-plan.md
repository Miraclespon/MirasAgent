# Tools Module Refactor Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Split the 406-line monolithic `tools.py` into a `tools/` package with BaseTool abstract class, ToolResult structured returns, ToolManager singleton, lifecycle hooks, and per-tool files.

**Architecture:** Each tool is a `BaseTool` subclass in its own file under `tools/`. `ToolManager` auto-discovers them from `__all__`, exposes `TOOLS`/`TOOL_HANDLERS` for backward compatibility. Pydantic `BaseModel` subclasses define tool parameters — `model_json_schema()` auto-generates Anthropic tool schemas. The agent loop in `main.py` uses `ToolManager.create_tool()` + lifecycle hooks instead of directly calling LangChain tool handlers.

**Tech Stack:** Python, Pydantic v2, no new dependencies (removes `langchain_core.tools` dependency)

---

### Task 1: Create `tools/base.py` — BaseTool + ToolResult

**Files:**
- Create: `tools/base.py`

- [ ] **Step 1: Create `tools/` directory**

```bash
mkdir -p tools
```

- [ ] **Step 2: Write `tools/base.py`**

```python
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

    # ── Lifecycle hooks ──

    def on_create(self) -> None:
        """Called immediately after instantiation."""
        pass

    def before_execute(self, **kwargs) -> ToolResult | None:
        """Called before execute(). Return ToolResult to short-circuit (skip execute)."""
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
```

- [ ] **Step 3: Verify imports**

```bash
python -c "from tools.base import BaseTool, ToolResult; print('OK')"
```

Expected: `OK`

---

### Task 2: Create `tools/utils.py` — truncate + safe_path

**Files:**
- Create: `tools/utils.py`

- [ ] **Step 1: Write `tools/utils.py`**

```python
"""Shared utilities for tools: path safety, output truncation."""

from pathlib import Path
from config import WORKDIR


def safe_path(path_str: str) -> Path:
    """Resolve a path within WORKDIR. Raises if path escapes workspace."""
    p = (WORKDIR / path_str).resolve()
    if not p.is_relative_to(WORKDIR):
        raise ValueError(f"Path escapes workspace: {path_str}")
    return p


def truncate_head(text: str, max_lines: int = 2000, max_bytes: int = 50000) -> tuple[str, dict]:
    """Keep the first N lines/bytes. For read/glob/grep tools.
    Returns (truncated_text, metadata_dict)."""
    info = {"truncated": False, "total_lines": 0, "output_lines": 0, "total_bytes": len(text.encode("utf-8"))}

    raw_bytes = text.encode("utf-8")
    if len(raw_bytes) > max_bytes:
        text = raw_bytes[:max_bytes].decode("utf-8", errors="replace")
        info["truncated"] = True

    lines = text.splitlines()
    info["total_lines"] = len(lines)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        info["truncated"] = True
        info["output_lines"] = len(lines)
    else:
        info["output_lines"] = len(lines)

    return "\n".join(lines), info


def truncate_tail(text: str, max_lines: int = 2000, max_bytes: int = 50000) -> tuple[str, dict]:
    """Keep the last N lines/bytes. For bash tool.
    Returns (truncated_text, metadata_dict)."""
    info = {"truncated": False, "total_lines": 0, "output_lines": 0, "total_bytes": len(text.encode("utf-8"))}

    raw_bytes = text.encode("utf-8")
    if len(raw_bytes) > max_bytes:
        text = raw_bytes[-max_bytes:].decode("utf-8", errors="replace")
        info["truncated"] = True

    lines = text.splitlines()
    info["total_lines"] = len(lines)
    if len(lines) > max_lines:
        lines = lines[-max_lines:]
        info["truncated"] = True
        info["output_lines"] = len(lines)
    else:
        info["output_lines"] = len(lines)

    return "\n".join(lines), info
```

- [ ] **Step 2: Verify**

```bash
python -c "from tools.utils import truncate_head, truncate_tail, safe_path; print('OK')"
```

Expected: `OK`

---

### Task 3: Create `tools/manager.py` — ToolManager singleton

**Files:**
- Create: `tools/manager.py`

- [ ] **Step 1: Write `tools/manager.py`**

```python
"""ToolManager — singleton registry for tool discovery, creation, and lifecycle."""

import threading
from .base import BaseTool, ToolResult


class ToolManager:
    """Thread-safe singleton that discovers, creates, and manages tool instances.

    Usage:
        mgr = ToolManager()
        mgr._auto_discover()
        tool = mgr.create_tool("bash")
        result = tool.execute(command="echo hi")
    """

    _instance: "ToolManager | None" = None
    _lock = threading.Lock()

    def __new__(cls) -> "ToolManager":
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = super().__new__(cls)
                    cls._instance._initialized = False
        return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self.tool_classes: dict[str, type[BaseTool]] = {}
        self._instances: dict[str, BaseTool] = {}
        self._initialized = True

    def _auto_discover(self) -> None:
        """Scan tools/__init__.py __all__ for BaseTool subclasses."""
        from tools import __all__ as tool_names
        import tools as pkg

        for name in tool_names:
            cls = getattr(pkg, name, None)
            if isinstance(cls, type) and issubclass(cls, BaseTool) and cls is not BaseTool:
                self.tool_classes[cls.name] = cls

    def create_tool(self, name: str) -> BaseTool | None:
        """Lazy-instantiate a tool by name. Returns None if not found."""
        if name in self._instances:
            return self._instances[name]

        cls = self.tool_classes.get(name)
        if cls is None:
            return None

        instance = cls()
        instance.on_create()
        self._instances[name] = instance
        return instance

    def get_tool_schema(self, name: str) -> dict | None:
        """Get Anthropic-compatible schema for a single tool."""
        tool = self.create_tool(name)
        return tool.get_json_schema() if tool else None

    def get_all_schemas(self) -> list[dict]:
        """Get Anthropic-compatible tool schemas for all registered tools."""
        schemas = []
        for name in self.tool_classes:
            tool = self.create_tool(name)
            if tool:
                schemas.append(tool.get_json_schema())
        return schemas

    def get_all_handlers(self) -> dict[str, BaseTool]:
        """Get name -> BaseTool instance dict for all registered tools."""
        handlers = {}
        for name in self.tool_classes:
            tool = self.create_tool(name)
            if tool:
                handlers[name] = tool
        return handlers

    def close_all(self) -> None:
        """Call close() on every tool instance."""
        for tool in self._instances.values():
            try:
                tool.close()
            except Exception:
                pass
        self._instances.clear()

    def execute_tool(self, name: str, **kwargs) -> ToolResult:
        """Full lifecycle execution: before -> execute -> after.
        Used as the canonical entry point for tool calls."""
        tool = self.create_tool(name)
        if tool is None:
            return ToolResult.fail(f"Unknown tool: {name}")

        # before_execute may short-circuit
        short = tool.before_execute(**kwargs)
        if short is not None:
            return short

        result = tool.execute(**kwargs)
        tool.after_execute(result)
        return result
```

- [ ] **Step 2: Verify**

```bash
python -c "from tools.manager import ToolManager; print('OK')"
```

Expected: `OK`

---

### Task 4: Create simple tool files — bash, read, write, edit, glob, grep

**Files:**
- Create: `tools/bash.py`
- Create: `tools/read.py`
- Create: `tools/write.py`
- Create: `tools/edit.py`
- Create: `tools/glob.py`
- Create: `tools/grep.py`

All six files follow the same template. Original logic from `tools.py` is preserved in `execute()`.

- [ ] **Step 1: Write `tools/bash.py`**

```python
import subprocess
from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult
from .utils import truncate_tail, safe_path
from config import WORKDIR


class BashArgs(BaseModel):
    command: str = Field(description="The shell command to run")
    run_in_background: bool = Field(default=False, description="Run this command as a background task. Use for long-running operations.")


class BashTool(BaseTool):
    name = "bash"
    description = "Run a shell command."
    args_schema = BashArgs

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
```

- [ ] **Step 2: Write `tools/read.py`**

```python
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
```

- [ ] **Step 3: Write `tools/write.py`**

```python
from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult
from .utils import safe_path


class WriteArgs(BaseModel):
    path: str = Field(description="File path to write to (relative to workspace)")
    content: str = Field(description="Content to write to the file")


class WriteTool(BaseTool):
    name = "write_file"
    description = "Write content to a file."
    args_schema = WriteArgs

    def execute(self, path: str, content: str) -> ToolResult:
        try:
            file_path = safe_path(path)
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text(content, encoding="utf-8")
            return ToolResult.success(f"Wrote {len(content)} bytes to {path}")
        except Exception as e:
            return ToolResult.fail(f"Error: {e}")
```

- [ ] **Step 4: Write `tools/edit.py`**

```python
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
```

- [ ] **Step 5: Write `tools/glob.py`**

```python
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
```

- [ ] **Step 6: Write `tools/grep.py`**

```python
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
```

- [ ] **Step 7: Verify individual tools**

```bash
python -c "from tools.bash import BashTool; t=BashTool(); print(t.get_json_schema()['name'])"
python -c "from tools.read import ReadTool; t=ReadTool(); print(t.get_json_schema()['name'])"
python -c "from tools.write import WriteTool; t=WriteTool(); print(t.get_json_schema()['name'])"
python -c "from tools.edit import EditTool; t=EditTool(); print(t.get_json_schema()['name'])"
python -c "from tools.glob import GlobTool; t=GlobTool(); print(t.get_json_schema()['name'])"
python -c "from tools.grep import GrepTool; t=GrepTool(); print(t.get_json_schema()['name'])"
```

Expected: prints each tool name correctly.

---

### Task 5: Create `tools/todo_write.py`

**Files:**
- Create: `tools/todo_write.py`

- [ ] **Step 1: Write `tools/todo_write.py`**

```python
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
```

- [ ] **Step 2: Verify**

```bash
python -c "from tools.todo_write import TodoWriteTool; t=TodoWriteTool(); print(t.get_json_schema()['name'])"
```

Expected: `todo_write`

---

### Task 6: Create `tools/load_skill.py`, `tools/compact.py`, `tools/subagent.py`

**Files:**
- Create: `tools/load_skill.py`
- Create: `tools/compact.py`
- Create: `tools/subagent.py`

- [ ] **Step 1: Write `tools/load_skill.py`**

```python
from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult
import skills


class LoadSkillArgs(BaseModel):
    name: str = Field(description="Name of the skill to load")


class LoadSkillTool(BaseTool):
    name = "load_skill"
    description = "Load the full content of a skill by name."
    args_schema = LoadSkillArgs

    def execute(self, name: str) -> ToolResult:
        try:
            content = skills.load_skill(name)
            return ToolResult.success(content)
        except Exception as e:
            return ToolResult.fail(f"Error: {e}")
```

- [ ] **Step 2: Write `tools/compact.py`**

```python
from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult


class CompactArgs(BaseModel):
    focus: str = Field(default="", description="Hint for what to keep during compaction")


class CompactTool(BaseTool):
    name = "compact"
    description = "Summarize earlier conversation to free context space. Provides a focus hint for what to keep."
    args_schema = CompactArgs

    def execute(self, focus: str = "") -> ToolResult:
        return ToolResult.success("[Compacted]")
```

- [ ] **Step 3: Write `tools/subagent.py`**

```python
from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult
from config import _SUB_TOOL_NAMES


class SubagentArgs(BaseModel):
    description: str = Field(description="Task description for the subagent. Be specific about what to accomplish.")


class SubagentTool(BaseTool):
    name = "subagent"
    description = "Launch a subagent for a complex subtask. Returns only the final conclusion."
    args_schema = SubagentArgs

    def execute(self, description: str) -> ToolResult:
        from .manager import ToolManager
        from subagent import run_subagent

        mgr = ToolManager()
        tool_names = _SUB_TOOL_NAMES
        # Build tools list and handlers dict for subagent (subset of all tools)
        subagent_handlers = {name: mgr.create_tool(name) for name in tool_names if mgr.create_tool(name)}
        schemas = [mgr.get_tool_schema(name) for name in tool_names if name in mgr.tool_classes]

        try:
            output = run_subagent(description, schemas, subagent_handlers)
            return ToolResult.success(output)
        except Exception as e:
            return ToolResult.fail(f"Error: {e}")
```

- [ ] **Step 4: Verify**

```bash
python -c "from tools.load_skill import LoadSkillTool; print('OK')"
python -c "from tools.compact import CompactTool; print('OK')"
python -c "from tools.subagent import SubagentTool; print('OK')"
```

---

### Task 7: Create `tools/task.py` — 5 task management tools

**Files:**
- Create: `tools/task.py`

- [ ] **Step 1: Write `tools/task.py`**

```python
"""Task management tools: create, list, get, claim, complete."""

from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult
from utils.utils import create_xml
from task import create_task, list_tasks, get_task, claim_task, complete_task


# ── CreateTask ──

class CreateTaskArgs(BaseModel):
    subject: str = Field(description="Task subject")
    description: str = Field(default="", description="The description of task")
    blockedBy: list[str] = Field(
        default_factory=list,
        description="REAL task IDs from previous create_task returns (e.g., 'task_1782370574_0557'). NEVER invent IDs like 'task_1'."
    )


class CreateTaskTool(BaseTool):
    name = "create_task"
    description = "Create a new task. Returns the task ID — capture it for blockedBy. Create tasks ONE at a time: create prerequisites first, then use their returned IDs for dependent tasks. Do NOT batch-create dependent tasks in one turn."
    args_schema = CreateTaskArgs

    def execute(self, subject: str, description: str = "", blockedBy: list[str] | None = None) -> ToolResult:
        blockedBy = blockedBy or []
        task = create_task(subject, description, blockedBy)
        deps = f" (blockedBy: {', '.join(blockedBy)})" if blockedBy else ""
        print(f"  \033[34m[create] {task.subject}{deps}\033[0m")
        text = create_xml("Task", task_id=task.id, subject=task.subject, blockedBy=task.blockedBy)
        return ToolResult.success(f"Created Task:{text}")


# ── ListTasks ──

class ListTasksArgs(BaseModel):
    pass


class ListTasksTool(BaseTool):
    name = "list_tasks"
    description = "List all tasks with status, owner, and dependencies."
    args_schema = ListTasksArgs

    def execute(self) -> ToolResult:
        tasks = list_tasks()
        if not tasks:
            return ToolResult.success("No tasks. Use create_task to add some.")
        lines = []
        for t in tasks:
            icon = {"pending": "○", "in_progress": "●", "completed": "✓"}.get(t.status, "?")
            deps = f" (blockedBy: {', '.join(t.blockedBy)})" if t.blockedBy else ""
            owner = f" [{t.owner}]" if t.owner else ""
            lines.append(f"  {icon} {t.id}: {t.subject} [{t.status}]{owner}{deps}")
        return ToolResult.success("\n".join(lines))


# ── GetTask ──

class GetTaskArgs(BaseModel):
    task_id: str = Field(description="The task ID to look up")


class GetTaskTool(BaseTool):
    name = "get_task"
    description = "Get full details of a specific task by ID."
    args_schema = GetTaskArgs

    def execute(self, task_id: str) -> ToolResult:
        try:
            return ToolResult.success(get_task(task_id))
        except FileNotFoundError:
            return ToolResult.fail(f"Error: Task {task_id} not found")


# ── ClaimTask ──

class ClaimTaskArgs(BaseModel):
    task_id: str = Field(description="The task ID to claim")


class ClaimTaskTool(BaseTool):
    name = "claim_task"
    description = "Claim a pending task. Sets owner, changes status to in_progress."
    args_schema = ClaimTaskArgs

    def execute(self, task_id: str) -> ToolResult:
        try:
            claim_task(task_id, owner="agent")
            return ToolResult.success(f"Claimed {task_id}")
        except Exception as e:
            return ToolResult.fail(f"Error: {e}")


# ── CompleteTask ──

class CompleteTaskArgs(BaseModel):
    task_id: str = Field(description="The task ID to complete")


class CompleteTaskTool(BaseTool):
    name = "complete_task"
    description = "Complete an in-progress task. Reports unblocked downstream tasks."
    args_schema = CompleteTaskArgs

    def execute(self, task_id: str) -> ToolResult:
        try:
            return ToolResult.success(complete_task(task_id))
        except Exception as e:
            return ToolResult.fail(f"Error: {e}")
```

- [ ] **Step 2: Verify**

```bash
python -c "from tools.task import CreateTaskTool, ListTasksTool, GetTaskTool, ClaimTaskTool, CompleteTaskTool; print('OK')"
```

---

### Task 8: Create `tools/multi_agent.py` — 9 multi-agent tools

**Files:**
- Create: `tools/multi_agent.py`

- [ ] **Step 1: Write `tools/multi_agent.py`**

```python
"""Multi-agent protocol tools."""

import time
from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult
from config import _SUB_TOOL_NAMES
from protocol import InboxMessage, InboxMetadata, PendingRequest, InboxMsgType, InboxMsgStatus
from multi_agent import BUS, spawn_teammate_thread, new_request_id, list_teammates


# ── SpawnTeammate ──

class SpawnTeammateArgs(BaseModel):
    name: str = Field(description="Name for the new teammate agent")
    role: str = Field(description="Role description (e.g., 'code reviewer')")
    prompt: str = Field(description="Initial task prompt for the teammate")


class SpawnTeammateTool(BaseTool):
    name = "spawn_teammate"
    description = "[protocol] Spawn a teammate agent."
    args_schema = SpawnTeammateArgs

    def execute(self, name: str, role: str, prompt: str) -> ToolResult:
        from .manager import ToolManager
        mgr = ToolManager()
        tool_names = _SUB_TOOL_NAMES
        schemas = [mgr.get_tool_schema(n) for n in tool_names if n in mgr.tool_classes]
        handlers = {n: mgr.create_tool(n) for n in tool_names if mgr.create_tool(n)}
        try:
            result = spawn_teammate_thread(name, role, prompt, schemas, handlers)
            return ToolResult.success(result)
        except Exception as e:
            return ToolResult.fail(f"Error: {e}")


# ── RequestShutdown ──

class RequestShutdownArgs(BaseModel):
    teammate: str = Field(description="Name of the teammate to shut down")


class RequestShutdownTool(BaseTool):
    name = "request_shutdown"
    description = "[protocol] Request a teammate to shut down."
    args_schema = RequestShutdownArgs

    def execute(self, teammate: str) -> ToolResult:
        req_id = new_request_id()
        msg = InboxMessage(
            sender="lead", target=teammate,
            content="Please shut down gracefully.",
            msg_type=InboxMsgType.SHUTDOWN_REQUEST,
            metadata=InboxMetadata(request_id=req_id),
            ts=time.time(),
        )
        BUS.pending_requests[req_id] = PendingRequest(msg=msg)
        BUS.send_with_msg(msg)
        print(f"  \033[35m[protocol] shutdown_request → {teammate} ({req_id})\033[0m")
        return ToolResult.success(f"Shutdown request sent to {teammate} (req: {req_id})")


# ── ListTeammates ──

class ListTeammatesArgs(BaseModel):
    pass


class ListTeammatesTool(BaseTool):
    name = "list_teammates"
    description = "[protocol] List all teammates."
    args_schema = ListTeammatesArgs

    def execute(self) -> ToolResult:
        teammates = list_teammates()
        if not teammates:
            return ToolResult.success("No teammates.")
        return ToolResult.success("\n".join(f"  {t}" for t in teammates))


# ── SendMessage ──

class SendMessageArgs(BaseModel):
    to: str = Field(description="Recipient agent name")
    content: str = Field(description="Message text")


class SendMessageTool(BaseTool):
    name = "send_message"
    description = "[informal] Send a casual chat message. Never use this for protocol conversation."
    args_schema = SendMessageArgs

    def execute(self, to: str, content: str) -> ToolResult:
        BUS.send("lead", to, content)
        return ToolResult.success(f"Sent to {to}")


# ── ReleaseRequest ──

class ReleaseRequestArgs(BaseModel):
    teammate: str = Field(description="Target teammate name")
    task: str = Field(description="Task description to delegate")


class ReleaseRequestTool(BaseTool):
    name = "release_request"
    description = "[protocol] Release a task or request a plan from a teammate. This is how you delegate."
    args_schema = ReleaseRequestArgs

    def execute(self, teammate: str, task: str) -> ToolResult:
        BUS.send("lead", teammate, task, InboxMsgType.RELEASE_REQUEST)
        print(f"  \033[35m[protocol] release_request → {teammate}\033[0m")
        return ToolResult.success(f"Task released to {teammate}")


# ── ReviewPlan ──

class ReviewPlanArgs(BaseModel):
    request_id: str = Field(description="The request ID from the plan notification (looks like 'req_123456')")
    approve: bool = Field(description="True to approve the plan, False to reject")
    feedback: str = Field(default="", description="Optional feedback for the teammate")


class ReviewPlanTool(BaseTool):
    name = "review_plan"
    description = "[protocol] REQUIRED when a plan arrives in inbox. Approve or reject a submitted plan by request_id."
    args_schema = ReviewPlanArgs

    def execute(self, request_id: str, approve: bool, feedback: str = "") -> ToolResult:
        request = BUS.pending_requests.get(request_id)
        if not request:
            return ToolResult.fail(f"Request {request_id} not found")
        if request.status != InboxMsgStatus.PENDING:
            return ToolResult.fail(f"Request {request_id} already {request.status}")
        BUS.send("lead", request.msg.sender,
                 content=feedback,
                 msg_type=InboxMsgType.PLAN_APPROVAL_RESPONSE,
                 metadata={"request_id": request_id, "approve": approve})
        icon = "✓" if approve else "✗"
        print(f"  \033[32m[protocol] plan {icon} ({request_id})\033[0m")
        return ToolResult.success(f"Plan {'approved' if approve else 'rejected'} ({request_id})")


# ── SubmitPlan ──

class SubmitPlanArgs(BaseModel):
    from_agent: str = Field(description="Your agent name")
    plan: str = Field(description="The plan content to submit for review")


class SubmitPlanTool(BaseTool):
    name = "submit_plan"
    description = "[protocol] Submit a plan to the Lead for review and approval."
    args_schema = SubmitPlanArgs

    def execute(self, from_agent: str, plan: str) -> ToolResult:
        req_id = new_request_id()
        m = InboxMessage(
            sender=from_agent, target="lead",
            content=plan,
            msg_type=InboxMsgType.PLAN_APPROVAL_REQUEST,
            metadata=InboxMetadata(request_id=req_id),
            ts=time.time(),
        )
        BUS.send_with_msg(m)
        BUS.pending_requests[req_id] = PendingRequest(msg=m, status=InboxMsgStatus.PENDING)
        print(f"  \033[35m[protocol] plan_approval_request ({req_id})\033[0m")
        return ToolResult.success(f"Plan submitted (req: {req_id}). Waiting for Lead approval.")


# ── SubmitResult ──

class SubmitResultArgs(BaseModel):
    from_agent: str = Field(description="Your agent name")
    summary: str = Field(description="Brief description of the task and outcome")
    content: str = Field(description="The actual result — files created, output produced, key findings, etc.")


class SubmitResultTool(BaseTool):
    name = "submit_result"
    description = "[protocol] Submit completed work results to Lead. Put the actual output in content, brief description in summary."
    args_schema = SubmitResultArgs

    def execute(self, from_agent: str, summary: str, content: str) -> ToolResult:
        m = InboxMessage(
            sender=from_agent, target="lead",
            content=content,
            msg_type=InboxMsgType.RESULT,
            metadata=InboxMetadata(summary=summary),
            ts=time.time(),
        )
        BUS.send_with_msg(m)
        print(f"  \033[35m[protocol] result submitted by {from_agent}\033[0m")
        return ToolResult.success("Result submitted to Lead.")
```

- [ ] **Step 2: Verify**

```bash
python -c "from tools.multi_agent import SpawnTeammateTool, SubmitResultTool; print('OK')"
```

---

### Task 9: Create `tools/__init__.py` — package entry + backward compatibility

**Files:**
- Create: `tools/__init__.py`

- [ ] **Step 1: Write `tools/__init__.py`**

```python
"""Tools package — each tool is a BaseTool subclass in its own file.

Exports:
    ToolManager  — singleton for tool registration and execution
    BaseTool     — abstract base class
    ToolResult   — standardized result type
    TOOLS        — [backward compat] Anthropic-compatible tool schemas list
    TOOL_HANDLERS — [backward compat] name -> BaseTool instance dict
"""

from .base import BaseTool, ToolResult
from .manager import ToolManager

from .bash import BashTool
from .read import ReadTool
from .write import WriteTool
from .edit import EditTool
from .glob import GlobTool
from .grep import GrepTool
from .todo_write import TodoWriteTool
from .load_skill import LoadSkillTool
from .compact import CompactTool
from .subagent import SubagentTool
from .task import CreateTaskTool, ListTasksTool, GetTaskTool, ClaimTaskTool, CompleteTaskTool
from .multi_agent import (
    SpawnTeammateTool, RequestShutdownTool, ListTeammatesTool,
    SendMessageTool, ReleaseRequestTool, ReviewPlanTool,
    SubmitPlanTool, SubmitResultTool,
)

__all__ = [
    "BaseTool", "ToolResult", "ToolManager",
    "BashTool", "ReadTool", "WriteTool", "EditTool", "GlobTool", "GrepTool",
    "TodoWriteTool", "LoadSkillTool", "CompactTool", "SubagentTool",
    "CreateTaskTool", "ListTasksTool", "GetTaskTool", "ClaimTaskTool", "CompleteTaskTool",
    "SpawnTeammateTool", "RequestShutdownTool", "ListTeammatesTool",
    "SendMessageTool", "ReleaseRequestTool", "ReviewPlanTool",
    "SubmitPlanTool", "SubmitResultTool",
    "TOOLS", "TOOL_HANDLERS",
]


def _build_compat() -> tuple[list[dict], dict[str, BaseTool]]:
    """Initialize ToolManager and build backward-compatible TOOLS / TOOL_HANDLERS."""
    mgr = ToolManager()
    mgr._auto_discover()
    tools = mgr.get_all_schemas()
    handlers = mgr.get_all_handlers()
    return tools, handlers


TOOLS, TOOL_HANDLERS = _build_compat()
```

- [ ] **Step 2: Verify TOOLS and TOOL_HANDLERS**

```bash
python -c "from tools import TOOLS, TOOL_HANDLERS; print(f'{len(TOOLS)} tools'); print(list(TOOL_HANDLERS.keys()))"
```

Expected: prints tool count and all tool names.

---

### Task 10: Update `utils/utils.py` — execute_tool signature

**Files:**
- Modify: `utils/utils.py:3-8`

- [ ] **Step 1: Replace `execute_tool` function**

Old:
```python
def execute_tool(block, TOOL_HANDLERS) -> str:
    """Execute a tool call block, return output."""
    handler = TOOL_HANDLERS.get(block.name)
    if handler:
        return handler.invoke(block.input)
    return f"Unknown tool: {block.name}"
```

New:
```python
def execute_tool(block, tool_manager) -> "ToolResult":
    """Execute a tool call block via ToolManager lifecycle. Returns ToolResult."""
    from tools.base import ToolResult
    result = tool_manager.execute_tool(block.name, **block.input)
    return result
```

- [ ] **Step 2: Verify**

```bash
python -c "from utils.utils import execute_tool; print('OK')"
```

---

### Task 11: Update `main.py` — agent loop uses ToolResult

**Files:**
- Modify: `main.py:4,100,155,168,181,182`

- [ ] **Step 1: Update imports in `main.py`**

Replace line 4:
```python
from tools import TOOLS, TOOL_HANDLERS
```
With:
```python
from tools import TOOLS, ToolManager
```

- [ ] **Step 2: Update tool result processing in agent loop**

Replace the tool execution block (lines 144-185) with:

Old (for reference, lines 144-185):
```python
        results = []
        compact_happened = False

        for block in response.content:
            if block.type != "tool_use":
                continue

            blocked = trigger_hooks("PreToolUse", block)
            if blocked:
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": str(blocked)})
                continue

            if should_run_background(block.name, block.input):
                bg_id = start_background_task(block)
                results.append({"type": "tool_result",
                                "tool_use_id": block.id,
                                "content": f"[Background task {bg_id} started] "
                                           f"Command: {block.input.get('command', '')}. "
                                           f"Result will be available when complete."})
            else:
                output = execute_tool(block, TOOL_HANDLERS)
                if block.name == "todo_write":
                    todo_list_flag = True

                if block.name == "compact":
                    messages[:] = compact_history(messages)
                    compact_happened = True
                    break

                trigger_hooks("PostToolUse", block, output)
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": output})

        if compact_happened:
            continue
```

New:
```python
        results = []
        compact_happened = False
        mgr = ToolManager()

        for block in response.content:
            if block.type != "tool_use":
                continue

            blocked = trigger_hooks("PreToolUse", block)
            if blocked:
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": str(blocked)})
                continue

            if should_run_background(block.name, block.input):
                bg_id = start_background_task(block)
                results.append({"type": "tool_result",
                                "tool_use_id": block.id,
                                "content": f"[Background task {bg_id} started] "
                                           f"Command: {block.input.get('command', '')}. "
                                           f"Result will be available when complete."})
            else:
                result = execute_tool(block, mgr)
                if block.name == "todo_write":
                    todo_list_flag = True

                if block.name == "compact":
                    messages[:] = compact_history(messages)
                    compact_happened = True
                    break

                # Build content from ToolResult
                if result.ext_data.get("truncated"):
                    hint = f"[Output truncated: showing {result.ext_data['output_lines']}/{result.ext_data['total_lines']} lines]\n"
                    content = hint + str(result.result)
                else:
                    content = str(result.result)

                trigger_hooks("PostToolUse", block, content)
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": content})

        if compact_happened:
            continue
```

- [ ] **Step 3: Verify main.py can import**

```bash
python -c "from main import agent_loop; print('OK')"
```

---

### Task 12: Update `subagent.py` — use ToolManager

**Files:**
- Modify: `subagent.py:16-44`

- [ ] **Step 1: Replace `run_subagent` to work with BaseTool instances**

The subagent receives `tools` (schema list) and `handlers` (name -> BaseTool dict). `handler.execute()` replaces `handler.invoke()`.

```python
from config import client, MODEL, WORKDIR

SUB_SYSTEM = (
    f"You are a coding agent at {WORKDIR}. "
    "Complete the task you were given, then return a concise summary. "
    "Do not delegate further."
)


def _extract_text(content) -> str:
    if isinstance(content, list):
        return "\n".join(b.text for b in content if getattr(b, "type", None) == "text")
    return str(content)


def run_subagent(description: str, tools: list, handlers: dict) -> str:
    """Launch a subagent for a complex subtask. Returns only the final conclusion.
    
    handlers is now name -> BaseTool (was name -> LangChain tool).
    """
    messages = [{"role": "user", "content": description}]

    for _ in range(30):
        response = client.messages.create(
            model=MODEL, system=SUB_SYSTEM,
            messages=messages, tools=tools, max_tokens=8000,
        )
        messages.append({"role": "assistant", "content": response.content})

        if response.stop_reason != "tool_use":
            break

        results = []
        for block in response.content:
            if block.type == "tool_use":
                handler = handlers.get(block.name)
                if handler:
                    result = handler.execute(**block.input)
                    output = str(result.result)
                else:
                    output = f"Unknown: {block.name}"
                print(f"  \033[90m[sub] {block.name}: {str(output)[:100]}\033[0m")
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": output})
        messages.append({"role": "user", "content": results})

    for msg in reversed(messages):
        if msg["role"] == "assistant":
            text = _extract_text(msg["content"])
            if text:
                return text
    return "Subagent stopped without final answer."
```

The key change: `handler.invoke(block.input)` → `handler.execute(**block.input)`, and then `str(result.result)` to get the string.

- [ ] **Step 2: Verify**

```bash
python -c "from subagent import run_subagent; print('OK')"
```

---

### Task 13: Update `task.py` — background task worker

**Files:**
- Modify: `task.py:173-176`

- [ ] **Step 1: Update `start_background_task.worker()`**

Replace the import and call inside `worker()`:

```python
    def worker():
        from tools import ToolManager
        mgr = ToolManager()
        result = mgr.execute_tool(block.name, **block.input)
        with background_lock:
            background_tasks[bg_id]["status"] = TaskStatus.COMPLETED
            background_results[bg_id] = str(result.result)
```

- [ ] **Step 2: Verify**

```bash
python -c "from task import start_background_task; print('OK')"
```

---

### Task 14: Update `prompt/` references

**Files:**
- Modify: `prompt/prompt.py:9` — import path
- Modify: `prompt/sections/tools.py:3` — import path

- [ ] **Step 1: Verify prompt imports still work**

Both files import `from tools import TOOLS`. The new `tools/__init__.py` exports `TOOLS` with the same format (list of `{name, description, input_schema}` dicts), so these imports should work unchanged.

```bash
python -c "from prompt.prompt import get_system_prompt; print('OK')"
python -c "from prompt.sections.tools import build; print('OK')"
```

No code changes needed if `TOOLS` format is identical.

---

### Task 15: Delete old `tools.py` and verify

**Files:**
- Delete: `tools.py`

- [ ] **Step 1: Delete the old monolithic file**

```bash
rm tools.py
```

- [ ] **Step 2: Full import verification**

```bash
python -c "
from tools import TOOLS, TOOL_HANDLERS, ToolManager, BaseTool, ToolResult
assert len(TOOLS) > 0
assert len(TOOL_HANDLERS) > 0
print(f'{len(TOOLS)} tools, {len(TOOL_HANDLERS)} handlers')
for t in TOOLS:
    assert 'name' in t
    assert 'description' in t
    assert 'input_schema' in t
print('All schemas valid')
"
```

Expected: prints tool count and "All schemas valid".

- [ ] **Step 3: Test ToolManager lifecycle**

```bash
python -c "
from tools import ToolManager
mgr = ToolManager()
mgr._auto_discover()

# Test create + execute
tool = mgr.create_tool('bash')
result = tool.execute(command='echo hello')
assert result.status == 'success'
print(f'bash: {result}')

# Test unknown tool
result = mgr.execute_tool('nonexistent')
assert result.status == 'error'
print(f'unknown: {result}')

# Test close
mgr.close_all()
print('Lifecycle OK')
"
```

Expected: prints success messages and "Lifecycle OK".

- [ ] **Step 4: Run the prompt test**

```bash
python test/prompt_test.py 2>&1 | head -80
```

Expected: system prompt output with all sections.

- [ ] **Step 5: Commit**

```bash
git add tools/ tools.py utils/utils.py main.py subagent.py task.py
git commit -m "$(cat <<'EOF'
refactor: split tools.py into tools/ package with BaseTool + ToolManager

- Introduce BaseTool abstract class with 5 lifecycle hooks (on_create,
  before_execute, execute, after_execute, close)
- Add ToolResult structured return type (success/fail + ext_data)
- ToolManager singleton for auto-discovery, lazy instantiation, lifecycle
- Replace LangChain @tool decorator with Pydantic BaseModel args
- Each tool in its own file under tools/
- Output truncation utilities (truncate head/tail) in tools/utils.py
- Backward-compatible TOOLS/TOOL_HANDLERS exports via tools/__init__.py
- Update main.py agent loop to handle ToolResult objects
- Update subagent.py, task.py for new tool interface
EOF
)"
```

---

## Self-Review Checklist

1. **Spec coverage:** Every spec requirement maps to a task:
   - BaseTool + ToolResult → Task 1
   - ToolManager → Task 3
   - Pydantic args → Tasks 4-8 (every tool file)
   - Per-tool files → Tasks 4-8
   - Truncation → Task 2
   - Lifecycle hooks → Task 1 (defined), Tasks 3,11 (used)
   - Agent loop → Task 11
   - Backward compat → Task 9
2. **Placeholder scan:** No TBD, TODO, or vague instructions.
3. **Type consistency:** `ToolResult` has `.status`, `.result`, `.ext_data` — used consistently across Tasks 4-8, 11, 13. `BaseTool.execute()` returns `ToolResult` throughout.
