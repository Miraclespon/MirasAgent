# Task System Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the current simple task system with a topology-driven DAG task system that prevents LLM errors through framework enforcement.

**Architecture:** Tasks form a DAG stored as individual JSON files in `.tasks/`. Framework enforces valid state transitions (claim gate, cycle detection, finish gate). Task board is injected into system prompt at fixed position via the existing PromptBuilder section registry. Agent retains selection autonomy within framework-validated boundaries.

**Tech Stack:** Python stdlib (dataclasses, json, pathlib, threading), existing `create_xml` utility, existing PromptBuilder section registry.

---

### Task 1: Add TaskType enum

**Files:**
- Modify: `type/task_types.py`

- [ ] **Step 1: Add TaskType enum class**

```python
from enum import Enum


class TaskType(str, Enum):
    """Task type determines ID prefix and storage namespace."""
    GENERAL = "t"     # 普通任务
    BASH = "b"        # bash 后台任务
    AGENT = "a"       # agent/teammate 任务


class TaskStatus(str, Enum):
    """Task lifecycle states."""
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"
    COMPLETED = "completed"
```

- [ ] **Step 2: Commit**

```bash
git add type/task_types.py
git commit -m "feat: add TaskType enum for task categorization"
```

---

### Task 2: Add TASKS_DIR config

**Files:**
- Modify: `config.py`

- [ ] **Step 1: Add TASKS_DIR constant**

Add after `TOOL_RESULTS_DIR` line (after line 12):

```python
TASKS_DIR = WORKDIR / ".tasks"
```

- [ ] **Step 2: Commit**

```bash
git add config.py
git commit -m "feat: add TASKS_DIR config for task file storage"
```

---

### Task 3: Rewrite core task module

**Files:**
- Modify: `task.py` (rewrite)

This is the largest change. The core module provides: Task dataclass, ID generation with highwatermark, CRUD, cycle detection, auto-unblock, finish gate, and background task logic (moved to bottom, unchanged).

- [ ] **Step 1: Write the new task.py**

```python
"""Task DAG engine: structured task graph with framework-enforced state machine.

Framework decides what's legal; agent decides what to do within those bounds.

States:
    pending ──claim──→ in_progress ──complete──→ completed
       ↑                    │
       └──release───────────┘

    blocked ──(all deps met)──→ pending  (automatic)

Storage:
    .tasks/{id}.json           — task file (no 'blocks' field; computed at load)
    .tasks/{prefix}_highwatermark — monotonic ID counter per TaskType
"""

import json
import random
import threading
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path

from config import WORKDIR
from type.task_types import TaskType, TaskStatus

# ═══ storage paths ═══
TASKS_DIR = WORKDIR / ".tasks"
TASKS_DIR.mkdir(exist_ok=True)


# ═══ data model ═══

@dataclass
class Task:
    id: str
    type: TaskType
    group_id: str
    subject: str
    description: str
    status: TaskStatus
    owner: str | None
    blockedBy: list[str]
    created_at: str
    blocks: list[str] = field(default_factory=list)  # computed, never persisted


# ═══ ID generation ═══

def _gen_id(task_type: TaskType) -> str:
    """Generate unique {prefix}{seq} ID with per-type highwatermark.

    Each TaskType maintains an independent monotonic counter file.
    Even if older task files are deleted, the counter never goes backwards.
    """
    hw_path = TASKS_DIR / f"{task_type.value}_highwatermark"
    try:
        seq = int(hw_path.read_text().strip())
    except (FileNotFoundError, ValueError):
        seq = 0
    seq += 1
    hw_path.write_text(str(seq))
    return f"{task_type.value}{seq}"


def _gen_group_id() -> str:
    """Generate unique group identifier for a batch of related tasks."""
    return f"grp_{int(time.time())}_{random.randint(0, 9999):04d}"


# ═══ file helpers ═══

def _task_path(task_id: str) -> Path:
    return TASKS_DIR / f"{task_id}.json"


def _is_task_file(path: Path) -> bool:
    """True if this is a task JSON file (not a highwatermark or lock file)."""
    return path.suffix == ".json" and not path.stem.endswith("_highwatermark")


def load_task(task_id: str) -> Task:
    data = json.loads(_task_path(task_id).read_text("utf-8"))
    return Task(**data)


def save_task(task: Task) -> None:
    """Persist task to disk. The 'blocks' field is never stored — it's computed."""
    data = {k: v for k, v in asdict(task).items() if k != "blocks"}
    _task_path(task.id).write_text(json.dumps(data, indent=2, ensure_ascii=False), "utf-8")


# ═══ blocks computation ═══

def _compute_blocks(task_id: str) -> list[str]:
    """Find all tasks whose blockedBy includes task_id (downstream)."""
    blocks: list[str] = []
    for f in TASKS_DIR.glob("*.json"):
        if not _is_task_file(f) or f.stem == task_id:
            continue
        try:
            data = json.loads(f.read_text("utf-8"))
            if task_id in data.get("blockedBy", []):
                blocks.append(f.stem)
        except Exception:
            continue
    return blocks


def _enrich_blocks(tasks: list[Task]) -> list[Task]:
    """Set blocks on each task. Called by list_tasks."""
    # Build reverse index in one pass
    index: dict[str, list[str]] = {t.id: [] for t in tasks}
    for t in tasks:
        for dep_id in t.blockedBy:
            if dep_id in index:
                index[dep_id].append(t.id)
    for t in tasks:
        t.blocks = index[t.id]
    return tasks


# ═══ cycle detection ═══

def _would_create_cycle(task_id: str, new_blocked_by: list[str]) -> bool:
    """BFS: follow blockedBy chains. If task_id appears → cycle."""
    visited: set[str] = set()
    queue = list(new_blocked_by)
    while queue:
        dep_id = queue.pop(0)
        if dep_id == task_id:
            return True
        if dep_id in visited:
            continue
        visited.add(dep_id)
        try:
            dep = load_task(dep_id)
            queue.extend(dep.blockedBy)
        except (FileNotFoundError, Exception):
            continue
    return False


# ═══ status helpers ═══

def _initial_status(blocked_by: list[str]) -> TaskStatus:
    """Determine initial status based on dependencies.

    Returns PENDING if all deps are completed (or no deps), BLOCKED otherwise.
    A missing dep file means the dep was cleaned up (= completed).
    """
    if not blocked_by:
        return TaskStatus.PENDING
    for dep_id in blocked_by:
        dep_path = _task_path(dep_id)
        if not dep_path.exists():
            continue  # cleaned up = completed
        try:
            dep = load_task(dep_id)
            if dep.status != TaskStatus.COMPLETED:
                return TaskStatus.BLOCKED
        except Exception:
            continue
    return TaskStatus.PENDING


def _unblock_downstream(completed_task_id: str) -> list[Task]:
    """After completing a task, auto-transition unblocked downstream tasks.

    Scans all BLOCKED tasks. If a task's last unmet dependency was just
    satisfied, promotes it from blocked → pending.
    """
    unblocked: list[Task] = []
    for f in TASKS_DIR.glob("*.json"):
        if not _is_task_file(f):
            continue
        try:
            task = load_task(f.stem)
            if task.status != TaskStatus.BLOCKED:
                continue
            if completed_task_id not in task.blockedBy:
                continue
            # Re-check: are ALL deps now satisfied?
            if _initial_status(task.blockedBy) == TaskStatus.PENDING:
                task.status = TaskStatus.PENDING
                save_task(task)
                unblocked.append(task)
        except Exception:
            continue
    return unblocked


# ═══ public API ═══

def create_task(
    subject: str,
    description: str = "",
    task_type: TaskType = TaskType.GENERAL,
    blockedBy: list[str] | None = None,
    group_id: str | None = None,
) -> Task:
    """Create a new task. Returns the Task with its generated ID.

    If blockedBy deps are not all completed, the task starts as BLOCKED.
    group_id defaults to a new auto-generated group.
    """
    blocked_by = blockedBy or []
    task_id = _gen_id(task_type)
    grp = group_id or _gen_group_id()

    # Cycle check
    if _would_create_cycle(task_id, blocked_by):
        raise ValueError(f"Adding blockedBy={blocked_by} would create a dependency cycle")

    task = Task(
        id=task_id,
        type=task_type,
        group_id=grp,
        subject=subject,
        description=description,
        status=_initial_status(blocked_by),
        owner=None,
        blockedBy=blocked_by,
        created_at=time.strftime("%Y-%m-%dT%H:%M:%S"),
    )
    save_task(task)
    return task


def list_tasks() -> list[Task]:
    """Return all tasks sorted by creation order (ID). Blocks are populated."""
    tasks: list[Task] = []
    for f in sorted(TASKS_DIR.glob("*.json")):
        if not _is_task_file(f):
            continue
        try:
            tasks.append(load_task(f.stem))
        except Exception:
            continue
    return _enrich_blocks(tasks)


def get_task(task_id: str) -> str:
    """Get a single task as JSON string."""
    task = load_task(task_id)
    task.blocks = _compute_blocks(task_id)
    return json.dumps(asdict(task), indent=2, ensure_ascii=False)


def can_start(task_id: str) -> bool:
    """Check whether a task's dependencies are all satisfied."""
    task = load_task(task_id)
    for dep_id in task.blockedBy:
        dep_path = _task_path(dep_id)
        if not dep_path.exists():
            continue
        try:
            dep = load_task(dep_id)
            if dep.status != TaskStatus.COMPLETED:
                return False
        except Exception:
            continue
    return True


def claim_task(task_id: str, owner: str = "agent") -> None:
    """Claim a pending task. Uses exclusive file lock for atomicity.

    Raises ValueError if: task doesn't exist, status is not PENDING,
    dependencies are not satisfied, or another agent already holds the lock.
    """
    lock_path = _task_path(task_id).with_suffix(".lock")
    try:
        with open(lock_path, "x") as f:
            f.write(owner)
    except FileExistsError:
        raise ValueError(f"Task {task_id} is already claimed by another agent")

    try:
        task = load_task(task_id)
        if task.status != TaskStatus.PENDING:
            raise ValueError(f"Task {task_id} is {task.status.value}, cannot claim (must be pending)")
        if not can_start(task_id):
            unmet = []
            for dep_id in task.blockedBy:
                try:
                    if load_task(dep_id).status != TaskStatus.COMPLETED:
                        unmet.append(dep_id)
                except Exception:
                    continue
            raise ValueError(f"Task {task_id} is blocked by: {unmet}")
        task.owner = owner
        task.status = TaskStatus.IN_PROGRESS
        save_task(task)
    finally:
        lock_path.unlink(missing_ok=True)


def complete_task(task_id: str) -> str:
    """Mark a task as completed. Auto-unblocks downstream tasks.

    Returns a summary message including any newly unblocked tasks.
    The task FILE is preserved (not deleted) — cleanup happens at group level.
    """
    task = load_task(task_id)
    task.status = TaskStatus.COMPLETED
    save_task(task)

    unblocked = _unblock_downstream(task_id)
    msg = f"Completed {task_id} ({task.subject})"
    if unblocked:
        names = [f"{t.id} ({t.subject})" for t in unblocked]
        msg += f"\nUnblocked: {', '.join(names)}"
    return msg


def release_task(task_id: str, owner: str = "agent") -> None:
    """Release an in_progress task back to pending. Clears owner.

    Raises ValueError if the task is not in_progress or owned by someone else.
    """
    task = load_task(task_id)
    if task.status != TaskStatus.IN_PROGRESS:
        raise ValueError(f"Task {task_id} is {task.status.value}, cannot release")
    if task.owner and task.owner != owner:
        raise ValueError(f"Task {task_id} is owned by {task.owner}, not {owner}")
    task.status = TaskStatus.PENDING
    task.owner = None
    save_task(task)


def update_task(
    task_id: str,
    subject: str | None = None,
    description: str | None = None,
    blockedBy: list[str] | None = None,
) -> Task:
    """Update task fields. Only pending/blocked tasks can be modified.

    Changing blockedBy triggers cycle detection and status re-evaluation.
    """
    task = load_task(task_id)
    if task.status not in (TaskStatus.PENDING, TaskStatus.BLOCKED):
        raise ValueError(f"Task {task_id} is {task.status.value}, cannot update")

    if subject is not None:
        task.subject = subject
    if description is not None:
        task.description = description
    if blockedBy is not None:
        if _would_create_cycle(task_id, blockedBy):
            raise ValueError(f"blockedBy={blockedBy} would create a dependency cycle")
        task.blockedBy = blockedBy
        task.status = _initial_status(blockedBy)

    save_task(task)
    task.blocks = _compute_blocks(task_id)
    return task


def delete_task(task_id: str) -> None:
    """Delete a pending or blocked task. Cleans up downstream references.

    Raises ValueError if the task is in_progress (must release first).
    """
    task = load_task(task_id)
    if task.status == TaskStatus.IN_PROGRESS:
        raise ValueError(f"Task {task_id} is in_progress, release it first before deleting")

    # Remove this task ID from all other tasks' blockedBy lists
    for f in TASKS_DIR.glob("*.json"):
        if not _is_task_file(f) or f.stem == task_id:
            continue
        try:
            other = load_task(f.stem)
            if task_id in other.blockedBy:
                other.blockedBy = [x for x in other.blockedBy if x != task_id]
                # Re-evaluate status: removing a dep might unblock
                if other.status == TaskStatus.BLOCKED:
                    other.status = _initial_status(other.blockedBy)
                save_task(other)
        except Exception:
            continue

    _task_path(task_id).unlink()


# ═══ finish gate ═══

def all_completed(group_id: str) -> bool:
    """Check if every task in the given group is completed."""
    for f in TASKS_DIR.glob("*.json"):
        if not _is_task_file(f):
            continue
        try:
            task = load_task(f.stem)
            if task.group_id == group_id and task.status != TaskStatus.COMPLETED:
                return False
        except Exception:
            continue
    return True


def pending_tasks_summary(group_id: str) -> list[str]:
    """Return human-readable summary of incomplete tasks in a group."""
    lines: list[str] = []
    for f in sorted(TASKS_DIR.glob("*.json")):
        if not _is_task_file(f):
            continue
        try:
            task = load_task(f.stem)
            if task.group_id == group_id and task.status != TaskStatus.COMPLETED:
                status_icon = {
                    TaskStatus.PENDING: "○",
                    TaskStatus.IN_PROGRESS: "●",
                    TaskStatus.BLOCKED: "🔒",
                }.get(task.status, "?")
                lines.append(f"  {status_icon} {task.id}: {task.subject} [{task.status.value}]")
        except Exception:
            continue
    return lines


def cleanup_completed(group_id: str) -> list[str]:
    """Delete all completed task files in a group. Returns list of deleted IDs."""
    deleted: list[str] = []
    for f in TASKS_DIR.glob("*.json"):
        if not _is_task_file(f):
            continue
        try:
            task = load_task(f.stem)
            if task.group_id == group_id and task.status == TaskStatus.COMPLETED:
                _task_path(task.id).unlink()
                deleted.append(task.id)
        except Exception:
            continue
    return deleted


# ------------------------------------------------------------
#                       后台任务（保留不变）
# ------------------------------------------------------------

_bg_counter = 0
background_tasks: dict[str, dict] = {}
background_results: dict[str, str] = {}
background_lock = threading.Lock()


def is_slow_operation(tool_name: str, tool_input: dict) -> bool:
    if tool_name != "bash":
        return False
    cmd = tool_input.get("command", "").lower()
    slow_keywords = ["install", "build", "test", "deploy", "compile",
                     "docker build", "pip install", "npm install",
                     "cargo build", "pytest", "make"]
    return any(kw in cmd for kw in slow_keywords)


def should_run_background(tool_name: str, tool_input: dict) -> bool:
    if tool_input.get("run_in_background"):
        return True
    return is_slow_operation(tool_name, tool_input)


def start_background_task(block) -> str:
    global _bg_counter
    _bg_counter += 1
    bg_id = f"bg_{_bg_counter:04d}"

    def worker():
        from tools import ToolManager
        mgr = ToolManager()
        result = mgr.execute_tool(block.name, **block.input)
        with background_lock:
            background_tasks[bg_id]["status"] = "completed"
            background_results[bg_id] = str(result.result)

    with background_lock:
        background_tasks[bg_id] = {
            "tool_use_id": block.id,
            "command": block.input.get("command", ""),
            "status": "running",
        }
    thread = threading.Thread(target=worker, daemon=True)
    thread.start()
    return bg_id


def collect_background_results() -> list[str]:
    with background_lock:
        ready_ids = [bid for bid, task in background_tasks.items()
                     if task["status"] == "completed"]
    notifications = []
    for bg_id in ready_ids:
        with background_lock:
            task_info = background_tasks.pop(bg_id)
            output = background_results.pop(bg_id, "")
        notifications.append(
            f"<task_notification>\n"
            f"  <task_id>{bg_id}</task_id>\n"
            f"  <status>completed</status>\n"
            f"  <command>{task_info['command']}</command>\n"
            f"  <summary>{output[:200]}</summary>\n"
            f"</task_notification>")
    return notifications
```

- [ ] **Step 2: Commit**

```bash
git add task.py
git commit -m "feat: rewrite task engine with DAG, highwatermark, cycle detection, and finish gate"
```

---

### Task 4: Rewrite task prompt section

**Files:**
- Modify: `prompt/sections/task.py`

Replace the current minimal task lifecycle section with the full task board + execution protocol.

- [ ] **Step 1: Write the new task section**

```python
"""Task board + execution protocol section. Injected into system prompt."""

from task import list_tasks, TaskStatus
from utils.utils import create_xml


def _build_task_xml(task) -> str:
    """Render a single task as XML for the task board."""
    parts = [
        create_xml("ID", task.id),
        create_xml("Subject", task.subject),
    ]
    if task.description:
        parts.append(create_xml("Description", task.description))
    if task.blockedBy:
        parts.append(create_xml("BlockedBy", blockedBy=", ".join(task.blockedBy)))
    if task.blocks:
        parts.append(create_xml("Blocks", blocks=", ".join(task.blocks)))
    if task.owner:
        parts.append(create_xml("Owner", task.owner))
    inner = "".join(parts)
    return f"<Task>\n{inner}</Task>"


def build(builder, query=None, **_kw) -> str:
    tasks = list_tasks()
    if not tasks:
        return (
            "## Task Board\n\n"
            "No tasks yet. If this request involves multiple steps, "
            "use create_task to break it down into 3-7 subtasks before executing.\n\n"
            "## Task Execution Protocol\n\n"
            "1. If the request is complex, first use create_task to decompose it into subtasks\n"
            "2. Create tasks ONE at a time: create prerequisites first, "
            "then use their returned IDs for dependent tasks\n"
            "3. View the <Ready> section below and claim exactly ONE task\n"
            "4. Complete it before claiming the next\n"
            "5. If a task cannot be finished, call release_task to return it to the pool\n"
            "6. Do NOT end the turn while tasks remain incomplete"
        )

    ready = []
    blocked = []
    in_progress = []
    completed = []

    for t in tasks:
        if t.status == TaskStatus.PENDING:
            ready.append(t)
        elif t.status == TaskStatus.BLOCKED:
            blocked.append(t)
        elif t.status == TaskStatus.IN_PROGRESS:
            in_progress.append(t)
        elif t.status == TaskStatus.COMPLETED:
            completed.append(t)

    sections = []

    sections.append("## Task Board\n")

    # Ready (actionable)
    if ready:
        ready_xml = "".join(_build_task_xml(t) for t in ready)
        sections.append(f"<Ready>\n{ready_xml}</Ready>")
    else:
        no_ready = "(no tasks ready — blocked tasks will appear here when dependencies are met)"
        sections.append(f"<Ready>\n{no_ready}\n</Ready>")

    # Blocked
    if blocked:
        blocked_xml = "".join(_build_task_xml(t) for t in blocked)
        sections.append(f"<Blocked>\n{blocked_xml}</Blocked>")

    # In Progress
    if in_progress:
        prog_xml = "".join(_build_task_xml(t) for t in in_progress)
        sections.append(f"<InProgress>\n{prog_xml}</InProgress>")

    # Completed
    if completed:
        done_xml = "".join(_build_task_xml(t) for t in completed)
        sections.append(f"<Completed>\n{done_xml}</Completed>")

    # Execution protocol
    sections.append(
        "## Task Execution Protocol\n\n"
        "1. View the <Ready> section above — these are the tasks you can execute RIGHT NOW\n"
        "2. Choose exactly ONE task from <Ready> and call claim_task(task_id) to claim it\n"
        "3. Work on the claimed task using available tools, then call complete_task(task_id)\n"
        "4. After completing, the next ready task(s) will appear — claim the next one\n"
        "5. Never claim more than one task at a time\n"
        "6. If stuck on a task, call release_task(task_id) to return it to the pool\n"
        "7. If you need to change a task's description or dependencies, use update_task\n"
        "8. Delete unnecessary tasks with delete_task (only pending/blocked tasks can be deleted)\n"
        "9. Only call submit_result when ALL tasks are completed"
    )

    return "\n".join(sections)
```

- [ ] **Step 2: Commit**

```bash
git add prompt/sections/task.py
git commit -m "feat: rewrite task prompt section with XML board and execution protocol"
```

---

### Task 5: Update task tools

**Files:**
- Modify: `tools/task.py` (rewrite)

Replace all 5 existing tools + add 3 new tools. Uses the new `task.py` public API.

- [ ] **Step 1: Write the new tools/task.py**

```python
"""Task management tools: create, list, get, claim, complete, release, update, delete."""

from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult
from utils.utils import create_xml
from type.task_types import TaskType
from task import (
    create_task, list_tasks, get_task, claim_task, complete_task,
    release_task, update_task, delete_task,
)


# ── CreateTask ──

class CreateTaskArgs(BaseModel):
    subject: str = Field(description="Task subject — short and clear")
    description: str = Field(default="", description="What needs to be done + acceptance criteria")
    type: str = Field(default="t", description="Task type: 't' (general), 'b' (bash), 'a' (agent)")
    blockedBy: list[str] = Field(
        default_factory=list,
        description="IDs of tasks that must complete before this one can start. "
                    "Use the EXACT IDs returned by previous create_task calls (e.g., 't1'). "
                    "NEVER invent IDs."
    )
    group_id: str | None = Field(
        default=None,
        description="Group ID to add this task to. Leave empty for a new group."
    )


class CreateTaskTool(BaseTool):
    name = "create_task"
    description = (
        "Create a new task in the DAG. Returns the task ID — capture it for blockedBy. "
        "Create tasks ONE at a time: create prerequisites first, then use their returned IDs "
        "for dependent tasks. Do NOT batch-create dependent tasks in one turn."
    )
    args_schema = CreateTaskArgs
    risk_level: int = 2

    def execute(
        self, subject: str, description: str = "",
        type: str = "t", blockedBy: list[str] | None = None,
        group_id: str | None = None,
    ) -> ToolResult:
        blockedBy = blockedBy or []
        try:
            task_type = TaskType(type)
        except ValueError:
            return ToolResult.fail(f"Invalid task type '{type}'. Must be one of: t, b, a")

        try:
            task = create_task(
                subject=subject,
                description=description,
                task_type=task_type,
                blockedBy=blockedBy,
                group_id=group_id,
            )
        except ValueError as e:
            return ToolResult.fail(str(e))

        deps = f" (blockedBy: {', '.join(blockedBy)})" if blockedBy else ""
        status_note = " [BLOCKED]" if task.status.value == "blocked" else ""
        print(f"  \033[34m[create] {task.id}: {task.subject}{deps}{status_note}\033[0m")

        text = create_xml(
            "Task",
            task_id=task.id,
            subject=task.subject,
            status=task.status.value,
            blockedBy=", ".join(task.blockedBy),
            group_id=task.group_id,
        )
        return ToolResult.success(f"Created Task:{text}")


# ── ListTasks ──

class ListTasksArgs(BaseModel):
    pass


class ListTasksTool(BaseTool):
    name = "list_tasks"
    description = "List all tasks with status, owner, and dependency arrows."
    args_schema = ListTasksArgs
    risk_level: int = 1

    def execute(self) -> ToolResult:
        tasks = list_tasks()
        if not tasks:
            return ToolResult.success("No tasks. Use create_task to add some.")
        lines = []
        for t in tasks:
            icon = {
                "pending": "○", "in_progress": "●",
                "blocked": "🔒", "completed": "✓",
            }.get(t.status.value, "?")
            deps = f" ← ({', '.join(t.blockedBy)})" if t.blockedBy else ""
            downstream = f" → ({', '.join(t.blocks)})" if t.blocks else ""
            owner = f" [{t.owner}]" if t.owner else ""
            lines.append(
                f"  {icon} {t.id}: {t.subject} [{t.status.value}]{owner}{deps}{downstream}"
            )
        return ToolResult.success("\n".join(lines))


# ── GetTask ──

class GetTaskArgs(BaseModel):
    task_id: str = Field(description="The task ID to look up")


class GetTaskTool(BaseTool):
    name = "get_task"
    description = "Get full details of a specific task by ID."
    args_schema = GetTaskArgs
    risk_level: int = 1

    def execute(self, task_id: str) -> ToolResult:
        try:
            return ToolResult.success(get_task(task_id))
        except FileNotFoundError:
            return ToolResult.fail(f"Task {task_id} not found")


# ── ClaimTask ──

class ClaimTaskArgs(BaseModel):
    task_id: str = Field(description="The task ID to claim (must be in <Ready> section)")


class ClaimTaskTool(BaseTool):
    name = "claim_task"
    description = (
        "Claim a pending task from the <Ready> section. "
        "Only tasks in <Ready> are claimable — blocked or in-progress tasks will be rejected. "
        "Claim exactly ONE task at a time."
    )
    args_schema = ClaimTaskArgs
    risk_level: int = 2

    def execute(self, task_id: str) -> ToolResult:
        try:
            claim_task(task_id, owner="agent")
            return ToolResult.success(f"Claimed {task_id}")
        except (ValueError, FileNotFoundError) as e:
            return ToolResult.fail(str(e))


# ── CompleteTask ──

class CompleteTaskArgs(BaseModel):
    task_id: str = Field(description="The task ID to complete")


class CompleteTaskTool(BaseTool):
    name = "complete_task"
    description = (
        "Mark an in-progress task as completed. "
        "Automatically unblocks downstream tasks — they will appear in <Ready>."
    )
    args_schema = CompleteTaskArgs
    risk_level: int = 2

    def execute(self, task_id: str) -> ToolResult:
        try:
            return ToolResult.success(complete_task(task_id))
        except (FileNotFoundError, Exception) as e:
            return ToolResult.fail(str(e))


# ── ReleaseTask (NEW) ──

class ReleaseTaskArgs(BaseModel):
    task_id: str = Field(description="The task ID to release back to the pool")


class ReleaseTaskTool(BaseTool):
    name = "release_task"
    description = (
        "Release an in-progress task back to pending. "
        "Use when you cannot complete the current task and need to work on something else."
    )
    args_schema = ReleaseTaskArgs
    risk_level: int = 2

    def execute(self, task_id: str) -> ToolResult:
        try:
            release_task(task_id, owner="agent")
            return ToolResult.success(f"Released {task_id} back to pending")
        except (ValueError, FileNotFoundError) as e:
            return ToolResult.fail(str(e))


# ── UpdateTask (NEW) ──

class UpdateTaskArgs(BaseModel):
    task_id: str = Field(description="The task ID to update")
    subject: str | None = Field(default=None, description="New subject (optional)")
    description: str | None = Field(default=None, description="New description (optional)")
    blockedBy: list[str] | None = Field(
        default=None,
        description="New dependency list (optional). Replaces current blockedBy entirely."
    )


class UpdateTaskTool(BaseTool):
    name = "update_task"
    description = (
        "Update a pending or blocked task's subject, description, or dependencies. "
        "Cannot modify in-progress tasks (release first). "
        "Changing blockedBy triggers cycle detection."
    )
    args_schema = UpdateTaskArgs
    risk_level: int = 2

    def execute(
        self, task_id: str,
        subject: str | None = None,
        description: str | None = None,
        blockedBy: list[str] | None = None,
    ) -> ToolResult:
        try:
            task = update_task(
                task_id=task_id,
                subject=subject,
                description=description,
                blockedBy=blockedBy,
            )
            return ToolResult.success(
                f"Updated {task_id}: status={task.status.value}"
            )
        except (ValueError, FileNotFoundError) as e:
            return ToolResult.fail(str(e))


# ── DeleteTask (NEW) ──

class DeleteTaskArgs(BaseModel):
    task_id: str = Field(description="The task ID to delete (must be pending or blocked)")


class DeleteTaskTool(BaseTool):
    name = "delete_task"
    description = (
        "Delete a pending or blocked task. "
        "Removes the task and cleans up its references from other tasks' dependencies. "
        "Cannot delete in-progress tasks (release first)."
    )
    args_schema = DeleteTaskArgs
    risk_level: int = 2

    def execute(self, task_id: str) -> ToolResult:
        try:
            delete_task(task_id)
            return ToolResult.success(f"Deleted {task_id}")
        except (ValueError, FileNotFoundError) as e:
            return ToolResult.fail(str(e))
```

- [ ] **Step 2: Commit**

```bash
git add tools/task.py
git commit -m "feat: add release_task, update_task, delete_task tools; update existing task tools"
```

---

### Task 6: Register new tools

**Files:**
- Modify: `tools/__init__.py`

- [ ] **Step 1: Add new tool imports**

Change line 26 from:
```python
from .task import CreateTaskTool, ListTasksTool, GetTaskTool, ClaimTaskTool, CompleteTaskTool
```
To:
```python
from .task import (
    CreateTaskTool, ListTasksTool, GetTaskTool, ClaimTaskTool, CompleteTaskTool,
    ReleaseTaskTool, UpdateTaskTool, DeleteTaskTool,
)
```

Change the `__all__` list entries from:
```python
"CreateTaskTool", "ListTasksTool", "GetTaskTool", "ClaimTaskTool", "CompleteTaskTool",
```
To:
```python
"CreateTaskTool", "ListTasksTool", "GetTaskTool", "ClaimTaskTool", "CompleteTaskTool",
"ReleaseTaskTool", "UpdateTaskTool", "DeleteTaskTool",
```

- [ ] **Step 2: Commit**

```bash
git add tools/__init__.py
git commit -m "feat: register new task tools in tools package"
```

---

### Task 7: Add finish gate in agent loop

**Files:**
- Modify: `main.py`

Add a finish gate check before the `return` at line 138. When the agent's stop reason is not "tool_use", check if any active task group has incomplete tasks. If so, inject a blocking message instead of returning.

- [ ] **Step 1: Add finish gate before the `return` statement**

Replace lines 119-138 (from `if response.stop_reason != "tool_use":` to `return`) with:

```python
        # 模型不再需要工具调用 → 检查任务完成情况
        if response.stop_reason != "tool_use":
            # [hooks intercept] ON_STOP 调用
            force = hooks_registry.intercept(Event.ON_STOP, messages=messages)
            if force:
                messages.append({"role": "user", "content": force})
                continue

            # 多 Agent 场景：有活跃队友时不要退出
            from multi_agent import active_teammates
            if any(active_teammates.values()):
                reminder_content = (
                    "You have active teammates. Wait for their protocol messages "
                    "in inbox. Do NOT end the turn."
                )
                messages.append({"role": "user", "content": create_xml("Reminder", reminder_content)})
                continue

            # ── finish gate: 任务未完成时拒绝结束 ──
            from task import list_tasks, TaskStatus
            active_tasks = list_tasks()
            incomplete = [
                t for t in active_tasks
                if t.status != TaskStatus.COMPLETED
            ]
            if incomplete:
                summary_lines = []
                for t in incomplete:
                    icon = {
                        TaskStatus.PENDING: "○",
                        TaskStatus.IN_PROGRESS: "●",
                        TaskStatus.BLOCKED: "🔒",
                    }.get(t.status, "?")
                    summary_lines.append(
                        f"  {icon} {t.id}: {t.subject} [{t.status.value}]"
                    )
                block_msg = (
                    "Cannot end turn: the following tasks are still incomplete.\n\n"
                    + "\n".join(summary_lines)
                    + "\n\nContinue working on them. Claim a task from <Ready> "
                      "or complete your current in-progress task."
                )
                messages.append({"role": "user", "content": block_msg})
                continue

            # All tasks completed — clean up and exit
            if active_tasks:
                from task import cleanup_completed
                group_ids = set(t.group_id for t in active_tasks)
                for gid in group_ids:
                    deleted = cleanup_completed(gid)
                    if deleted:
                        print(f"  \033[32m[cleanup] deleted {len(deleted)} completed tasks: "
                              f"{', '.join(deleted)}\033[0m")

            # [memory maintain]
            maintain(_mem.lifecycle, _mem.distiller)
            return
```

- [ ] **Step 2: Commit**

```bash
git add main.py
git commit -m "feat: add finish gate to prevent ending with incomplete tasks"
```

---

### Task 8: Verify the full pipeline

- [ ] **Step 1: Run a smoke test — import check**

Run: `cd /e/project/agent/miracle && python -c "from task import *; print('task.py OK')"`
Expected: "task.py OK" with no import errors.

- [ ] **Step 2: Run a smoke test — create and claim flow**

Run:
```bash
cd /e/project/agent/miracle && python -c "
from task import *
from type.task_types import TaskType

# Create two tasks
t1 = create_task('Task 1', 'First task', TaskType.GENERAL)
print(f'Created {t1.id}: status={t1.status.value}')

t2 = create_task('Task 2', 'Second task', TaskType.GENERAL, blockedBy=[t1.id])
print(f'Created {t2.id}: status={t2.status.value} (should be blocked)')

# List
tasks = list_tasks()
for t in tasks:
    print(f'{t.id}: {t.subject} [{t.status.value}] blocks={t.blocks}')

# Claim t1 (should work)
claim_task(t1.id)
print(f'Claimed {t1.id}')

# Claim t2 (should fail — blocked)
try:
    claim_task(t2.id)
    print('ERROR: should have failed')
except ValueError as e:
    print(f'Correctly blocked: {e}')

# Complete t1
msg = complete_task(t1.id)
print(msg)

# Now t2 should be pending (auto-unblocked)
t2_after = load_task(t2.id)
print(f'{t2.id} status: {t2_after.status.value} (should be pending)')

# Cleanup
from task import cleanup_completed
cleanup_completed(t1.group_id)
print('Done')
"
```
Expected: t1 created as pending, t2 created as blocked, t1 claim succeeds, t2 claim fails with "blocked", t1 complete unblocks t2.

- [ ] **Step 3: Run a smoke test — cycle detection**

Run:
```bash
cd /e/project/agent/miracle && python -c "
from task import *
from type.task_types import TaskType

t1 = create_task('Task 1', 'First')
t2 = create_task('Task 2', 'Second', blockedBy=[t1.id])
try:
    update_task(t1.id, blockedBy=[t2.id])
    print('ERROR: should have detected cycle')
except ValueError as e:
    print(f'Cycle correctly detected: {e}')
cleanup_completed(t1.group_id)
"
```
Expected: "Cycle correctly detected: ...would create a dependency cycle"

- [ ] **Step 4: Commit final verification**

```bash
git add -A
git commit -m "test: add smoke tests for task system pipeline"
```
