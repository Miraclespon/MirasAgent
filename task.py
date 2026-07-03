"""Task DAG engine: structured task graph with framework-enforced state machine.

Framework decides what's legal; agent decides what to do within those bounds.

States:
    pending --claim--> in_progress --complete--> completed
       ^                    |
       +-------release------+

    blocked --(all deps met)--> pending  (automatic)

Storage:
    .tasks/{id}.json           -- task file (no 'blocks' field; computed at load)
    .tasks/{prefix}_highwatermark -- monotonic ID counter per TaskType
"""

import json
import random
import re
import threading
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path

from config import WORKDIR, TASKS_DIR
from type.task_types import TaskType, TaskStatus

# === storage paths ===
TASKS_DIR.mkdir(exist_ok=True)

_hw_lock = threading.Lock()

_TASK_ID_RE = re.compile(r'^[tab]\d+$')

def _validate_task_id(task_id: str) -> None:
    """Reject task IDs that could escape the .tasks directory."""
    if not _TASK_ID_RE.match(task_id):
        raise ValueError(f"Invalid task_id: {task_id!r}")


# === data model ===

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


# === ID generation ===

def _gen_id(task_type: TaskType) -> str:
    """Generate unique {prefix}{seq} ID with per-type highwatermark.

    Each TaskType maintains an independent monotonic counter file.
    Even if older task files are deleted, the counter never goes backwards.
    """
    hw_path = TASKS_DIR / f"{task_type.value}_highwatermark"
    with _hw_lock:
        try:
            seq = int(hw_path.read_text("utf-8").strip())
        except (FileNotFoundError, ValueError):
            seq = 0
        seq += 1
        hw_path.write_text(str(seq), "utf-8")
    return f"{task_type.value}{seq}"


def _gen_group_id() -> str:
    """Generate unique group identifier for a batch of related tasks."""
    return f"grp_{int(time.time())}_{random.randint(0, 9999):04d}"


# === file helpers ===

def _task_path(task_id: str) -> Path:
    return TASKS_DIR / f"{task_id}.json"


def _is_task_file(path: Path) -> bool:
    """True if this is a task JSON file (not a highwatermark or lock file)."""
    return path.suffix == ".json" and not path.stem.endswith("_highwatermark")


def load_task(task_id: str) -> Task:
    _validate_task_id(task_id)
    data = json.loads(_task_path(task_id).read_text("utf-8"))
    # Convert string fields back to enums
    data["type"] = TaskType(data["type"])
    data["status"] = TaskStatus(data["status"])
    return Task(**data)


def save_task(task: Task) -> None:
    """Persist task to disk. The 'blocks' field is never stored -- it's computed."""
    data = {k: v for k, v in asdict(task).items() if k != "blocks"}
    _task_path(task.id).write_text(json.dumps(data, indent=2, ensure_ascii=False), "utf-8")


# === blocks computation ===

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


# === cycle detection ===

def _would_create_cycle(task_id: str, new_blocked_by: list[str]) -> bool:
    """BFS: follow blockedBy chains. If task_id appears -> cycle."""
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


# === status helpers ===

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
    satisfied, promotes it from blocked -> pending.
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


# === public API ===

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
    _validate_task_id(task_id)
    task = load_task(task_id)
    task.blocks = _compute_blocks(task_id)
    return json.dumps(asdict(task), indent=2, ensure_ascii=False)


def can_start(task_id: str) -> bool:
    """Check whether a task's dependencies are all satisfied."""
    _validate_task_id(task_id)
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
    _validate_task_id(task_id)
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
    The task FILE is preserved (not deleted) -- cleanup happens at group level.
    """
    _validate_task_id(task_id)
    task = load_task(task_id)
    if task.status != TaskStatus.IN_PROGRESS:
        raise ValueError(f"Task {task_id} is {task.status.value}, cannot complete (must be in_progress)")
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
    _validate_task_id(task_id)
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
    _validate_task_id(task_id)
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
    _validate_task_id(task_id)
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


# === finish gate ===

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
                    TaskStatus.BLOCKED: "\U0001f512",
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


def scan_unclaimed_tasks() -> list[Task]:
    """Find pending, unowned tasks with all dependencies completed.

    Compatibility wrapper used by multi_agent.py idle_poll.
    """
    return [t for t in list_tasks()
            if t.status == TaskStatus.PENDING and not t.owner and can_start(t.id)]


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
