import ast
import json
import subprocess
import time
from pathlib import Path
from langchain_core.tools import tool
from config import WORKDIR, _SUB_TOOL_NAMES
from type.protocol_types import InboxMsgType, InboxMsgStatus
from pydantic import BaseModel, Field
from utils.utils import create_xml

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


@tool("grep")
def run_grep(pattern: str, glob_filter: str = "**/*.py", max_results: int = 50) -> str:
    """Search for a regex pattern in files. Use glob_filter to narrow scope."""
    import re
    import glob as g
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
        return "\n".join(hits) if hits else "(no matches)"
    except re.error as e:
        return f"Error: invalid regex — {e}"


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


class CreateTaskInput(BaseModel):
    subject: str = Field(description="Task subject")
    description: str = Field(description="The description of task")
    blockedBy: list[str] = Field(default=[],
                                 description="REAL task IDs from previous create_task returns (e.g., 'task_1782370574_0557'). NEVER invent IDs like 'task_1'.")


@tool("create_task", args_schema=CreateTaskInput,
      description="Create a new task. Returns the task ID — capture it for blockedBy. Create tasks ONE at a time: create prerequisites first, then use their returned IDs for dependent tasks. Do NOT batch-create dependent tasks in one turn.")
def run_create_task(subject: str, description: str = "",
                    blockedBy: list[str] = []) -> str:
    task = create_task(subject, description, blockedBy)
    deps = f" (blockedBy: {', '.join(blockedBy)})" if blockedBy else ""
    print(f"  \033[34m[create] {task.subject}{deps}\033[0m")
    text=create_xml("Task",task_id=task.id, subject=task.subject, blockedBy=task.blockedBy)
    return f"Created Task:{text}"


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
from multi_agent import BUS, spawn_teammate_thread, new_request_id, list_teammates
from protocol import InboxMessage, InboxMetadata, PendingRequest


@tool("spawn_teammate", description="[protocol] Spawn a teammate agent.")
def run_spawn_teammate(name: str, role: str, prompt: str) -> str:
    tools = [t for t in TOOLS if t["name"] in _SUB_TOOL_NAMES]
    handlers = {name: TOOL_HANDLERS[name] for name in _SUB_TOOL_NAMES}
    return spawn_teammate_thread(name, role, prompt, tools, handlers)


@tool("request_shutdown", description="[protocol] Request a teammate to shut down.")
def run_request_shutdown(teammate: str) -> str:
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
    print(f"  \033[35m[protocol] shutdown_request → {teammate} "
          f"({req_id})\033[0m")
    return f"Shutdown request sent to {teammate} (req: {req_id})"


@tool("list_teammates", description="[protocol] List all teammates.")
def run_list_teammates() -> str:
    teammates = list_teammates()
    if not teammates:
        return "No teammates."
    return "\n".join(f"  {t}" for t in teammates)


@tool("release_request",
      description="[protocol] Release a task or request a plan from a teammate. This is how you delegate")
def run_release_request(teammate: str, task: str) -> str:
    BUS.send("lead", teammate, task, InboxMsgType.RELEASE_REQUEST)
    print(f"  \033[35m[protocol] release_request → {teammate}\033[0m")
    return f"Task released to {teammate}"


class ReviewPlanInput(BaseModel):
    request_id: str = Field(description="The request ID from the plan notification (looks like 'req_123456')")
    approve: bool = Field(description="True to approve the plan, False to reject")
    feedback: str = Field(default="", description="Optional feedback for the teammate")


@tool("review_plan", args_schema=ReviewPlanInput,
      description="[protocol] REQUIRED when a plan arrives in inbox. Approve or reject a submitted plan by request_id.")
def run_review_plan(request_id: str, approve: bool, feedback: str = "") -> str:
    request = BUS.pending_requests.get(request_id)
    if not request:
        return f"Request {request_id} not found"
    if request.status != InboxMsgStatus.PENDING:
        return f"Request {request_id} already {request.status}"
    BUS.send("lead", request.msg.sender,
             content=feedback,
             msg_type=InboxMsgType.PLAN_APPROVAL_RESPONSE,
             metadata={"request_id": request_id, "approve": approve})
    icon = "✓" if approve else "✗"
    print(f"  \033[32m[protocol] plan {icon} ({request_id})\033[0m")
    return f"Plan {'approved' if approve else 'rejected'} ({request_id})"


@tool("send_message", description="[informal] Send a casual chat message. Never use this for protocol conversation.")
def run_send_message(to: str, content: str) -> str:
    BUS.send("lead", to, content)
    return f"Sent to {to}"


# 这个函数被注释掉了，因为 loop 中通过每轮循环都调用lead_handle_inbox函数，check_inbox已经实现，因此此方法已经冗余。
# @tool("check_inbox", description="Check Lead's inbox. Routes protocol responses via match_response.")
# def run_check_inbox() -> str:
#     msgs = BUS.read_inbox("lead")
#     if not msgs:
#         return "(inbox empty)"
#     lines = []
#     for m in msgs:
#         meta = m.metadata
#         req_id = meta.request_id
#         tag = f" [{m.msg_type} req:{req_id}]" if req_id else f" [{m.msg_type}]"
#         lines.append(f"  [{m.sender}]{tag} {m.content[:200]}")
#     return "\n".join(lines)


@tool("submit_plan", description="[protocol] Submit a plan to the Lead for review and approval.")
def run_submit_plan(from_agent: str, plan: str) -> str:
    req_id = new_request_id()
    m = InboxMessage(
        sender=from_agent, target="lead",
        content=plan,
        msg_type=InboxMsgType.PLAN_APPROVAL_REQUEST,
        metadata=InboxMetadata(request_id=req_id),
        ts=time.time(),
    )
    BUS.send_with_msg(m)
    BUS.pending_requests[req_id] = PendingRequest(
        msg=m, status=InboxMsgStatus.PENDING
    )
    print(f"  \033[35m[protocol] plan_approval_request ({req_id})\033[0m")
    return f"Plan submitted (req: {req_id}). Waiting for Lead approval."


class SubmitResultInput(BaseModel):
    from_agent: str = Field(description="Your agent name")
    summary: str = Field(description="Brief description of the task and outcome")
    content: str = Field(description="The actual result — files created, output produced, key findings, etc.")


@tool("submit_result", args_schema=SubmitResultInput,
      description="[protocol] Submit completed work results to Lead. Put the actual output in content, brief description in summary.")
def run_submit_result(from_agent: str, summary: str, content: str) -> str:
    m = InboxMessage(
        sender=from_agent, target="lead",
        content=content,
        msg_type=InboxMsgType.RESULT,
        metadata=InboxMetadata(summary=summary),
        ts=time.time(),
    )
    BUS.send_with_msg(m)
    print(f"  \033[35m[protocol] result submitted by {from_agent}\033[0m")
    return f"Result submitted to Lead."


# ------------------All Tools ----------------
_ALL_TOOLS = [
    # base tools
    run_bash, run_read, run_write, run_edit, run_glob, run_grep,
    run_todo_write,
    # skill tools
    _load_skill,
    # context tools
    _compact,
    # task tools
    run_create_task, run_list_tasks, run_get_task, run_claim_task, run_complete_task,
    # subagent tools
    spawn_subagent,
    # multi-agent tools
    run_spawn_teammate, run_send_message,
    run_request_shutdown, run_release_request, run_review_plan,
    run_submit_plan, run_submit_result, run_list_teammates,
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
