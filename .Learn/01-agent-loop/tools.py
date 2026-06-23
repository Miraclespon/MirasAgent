import ast
import json
import subprocess
from pathlib import Path
from langchain_core.tools import tool
from config import WORKDIR,_SUB_TOOL_NAMES


def safe_path(path_str: str) -> Path:
    p = (WORKDIR / path_str).resolve()
    if not p.is_relative_to(WORKDIR):
        raise ValueError(f"Path escapes workspace: {path_str}")
    return p


@tool("bash", description="Run a shell command.")
def run_bash(command: str, run_in_background: bool = False) -> str:
    try:
        r = subprocess.run(command, shell=True, cwd=WORKDIR,
                           capture_output=True, text=True, timeout=120,
                           encoding='utf-8', errors='replace')
        out = (r.stdout + r.stderr).strip()
        return out[:50000] if out else "(no output)"
    except subprocess.TimeoutExpired:
        return "Error: Timeout (120s)"


@tool("read_file", description="Read file contents. Set limit to read only first N lines (0 = all).")
def run_read(path: str, limit: int = 0) -> str:
    try:
        lines = safe_path(path).read_text(encoding='utf-8').splitlines()
        if limit and limit < len(lines):
            lines = lines[:limit] + [f"... ({len(lines) - limit} more lines)"]
        return "\n".join(lines)
    except Exception as e:
        return f"Error: {e}"


@tool("write_file")
def run_write(path: str, content: str) -> str:
    """Write content to a file."""
    try:
        file_path = safe_path(path)
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(content, encoding='utf-8')
        return f"Wrote {len(content)} bytes to {path}"
    except Exception as e:
        return f"Error: {e}"


@tool("edit_file")
def run_edit(path: str, old_text: str, new_text: str) -> str:
    """Replace exact text in a file once."""
    try:
        file_path = safe_path(path)
        text = file_path.read_text(encoding='utf-8')
        if old_text not in text:
            return f"Error: text not found in {path}"
        file_path.write_text(text.replace(old_text, new_text, 1), encoding='utf-8')
        return f"Edited {path}"
    except Exception as e:
        return f"Error: {e}"


@tool("glob")
def run_glob(pattern: str) -> str:
    """Find files matching a glob pattern."""
    import glob as g
    try:
        results = []
        for match in g.glob(pattern, root_dir=WORKDIR):
            if (WORKDIR / match).resolve().is_relative_to(WORKDIR):
                results.append(match)
        return "\n".join(results) if results else "(no matches)"
    except Exception as e:
        return f"Error: {e}"


# ---------------------------------------------------------------------------
# Todo management
# ---------------------------------------------------------------------------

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


@tool("todo_write")
def run_todo_write(todos: list) -> str:
    """Create and manage a task list. Each item: {content, status} where status is pending/in_progress/completed."""
    global CURRENT_TODOS
    todos, error = _normalize_todos(todos)
    if error:
        return error
    CURRENT_TODOS = todos
    lines = ["\n\033[33m## Current Tasks\033[0m"]
    icons = {"pending": " ", "in_progress": "\033[36m>\033[0m", "completed": "\033[32m✓\033[0m"}
    for t in CURRENT_TODOS:
        lines.append(f"  [{icons[t['status']]}] {t['content']}")
    print("\n".join(lines))
    return f"Updated {len(CURRENT_TODOS)} tasks"


# ---------------------------------------------------------------------------
# Tool registry — imports subagent AFTER all handlers are defined
# (subagent imports from handlers, so this must come last)
# ---------------------------------------------------------------------------

import skills
from subagent import run_subagent

@tool("subagent")
def spawn_subagent(description: str) -> str:
    """Launch a subagent for a complex subtask. Returns only the final conclusion."""
    tools = [t for t in TOOLS if t["name"] in _SUB_TOOL_NAMES]
    handlers = {name: TOOL_HANDLERS[name] for name in _SUB_TOOL_NAMES}
    return run_subagent(description, tools, handlers)


@tool("load_skill")
def _load_skill(name: str) -> str:
    """Load the full content of a skill by name."""
    return skills.load_skill(name)


@tool("compact")
def _compact(focus: str = "") -> str:
    """Summarize earlier conversation to free context space. Provides a focus hint for what to keep."""
    return "[Compacted]"


# ------------------Task Tools ----------------
from task import create_task, list_tasks, get_task, complete_task, claim_task


@tool("create_task", description="Create a new task with optional blockedBy dependencies.")
def run_create_task(subject: str, description: str = "",
                    blockedBy: list[str] | None = None) -> str:
    task = create_task(subject, description, blockedBy)
    deps = f" (blockedBy: {', '.join(blockedBy)})" if blockedBy else ""
    print(f"  \033[34m[create] {task.subject}{deps}\033[0m")
    return f"Created {task.id}: {task.subject}{deps}"


@tool("list_tasks", description="List all tasks with status, owner, and dependencies.")
def run_list_tasks() -> str:
    tasks = list_tasks()
    if not tasks:
        return "No tasks. Use create_task to add some."
    lines = []
    for t in tasks:
        icon = {"pending": "○", "in_progress": "●",
                "completed": "✓"}.get(t.status, "?")
        deps = f" (blockedBy: {', '.join(t.blockedBy)})" if t.blockedBy else ""
        owner = f" [{t.owner}]" if t.owner else ""
        lines.append(f"  {icon} {t.id}: {t.subject} "
                     f"[{t.status}]{owner}{deps}")
    return "\n".join(lines)


@tool("get_task", description="Get full details of a specific task by ID.")
def run_get_task(task_id: str) -> str:
    try:
        return get_task(task_id)
    except FileNotFoundError:
        return f"Error: Task {task_id} not found"


@tool("claim_task", description="Claim a pending task. Sets owner, changes status to in_progress.")
def run_claim_task(task_id: str) -> str:
    return claim_task(task_id, owner="agent")


@tool("complete_task", description="Complete an in-progress task. Reports unblocked downstream tasks.")
def run_complete_task(task_id: str) -> str:
    return complete_task(task_id)


# ------------------Multi Agents Tools ----------------
from mutil_agent import BUS, spawn_teammate_thread


@tool("spawn_teammate", description="Spawn a teammate agent in a background thread.")
def run_spawn_teammate(name: str, role: str, prompt: str) -> str:
    tools = [t for t in TOOLS if t["name"] in _SUB_TOOL_NAMES]
    handlers = {name: TOOL_HANDLERS[name] for name in _SUB_TOOL_NAMES}
    return spawn_teammate_thread(name, role, prompt, tools, handlers)


@tool("send_message", description="Send a message to a teammate via MessageBus.")
def run_send_message(to: str, content: str) -> str:
    BUS.send("lead", to, content)
    return f"Sent to {to}"


@tool("check_inbox", description="Check Lead's inbox for teammate messages.")
def run_check_inbox() -> str:
    msgs = BUS.read_inbox("lead")
    if not msgs:
        return "(inbox empty)"
    lines = []
    for m in msgs:
        lines.append(f"  [{m['from']}] {m['content'][:200]}")
    return "\n".join(lines)


_ALL_TOOLS = [
    # base tools
    run_bash, run_read, run_write, run_edit, run_glob,
    run_todo_write,
    # skill tools
    _load_skill,
    # context tools
    _compact,
    # task tools
    run_create_task, run_list_tasks, run_get_task, run_claim_task, run_complete_task,
    # subagent tools
    spawn_subagent,
    # multi agent tools
    run_spawn_teammate, run_send_message, run_check_inbox,
]


def _to_anthropic_schema(lc_tool_instance):
    schema = lc_tool_instance.get_input_schema().model_json_schema()
    return {
        "type": "object",
        "properties": schema.get("properties", {}),
        "required": schema.get("required", []),
    }


TOOLS = [
    {
        "name": t.name,
        "description": t.description,
        "input_schema": _to_anthropic_schema(t),
    }
    for t in _ALL_TOOLS
]

TOOL_HANDLERS = {t.name: t for t in _ALL_TOOLS}
