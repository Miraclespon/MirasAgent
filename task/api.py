"""Public API: create, claim, complete, release, update, delete tasks."""

import json
import time
from dataclasses import asdict
from task.models import Task, TaskType, TaskStatus, _validate_task_id
from task.store import TASKS_DIR, _task_path, _is_task_file, load_task, save_task, _gen_id, _gen_group_id
from task.graph import (
    _compute_blocks, _enrich_blocks, _would_create_cycle,
    _initial_status, _unblock_downstream,
)


def create_task(
    subject: str,
    description: str = "",
    task_type: TaskType = TaskType.GENERAL,
    blockedBy: list[str] | None = None,
    group_id: str | None = None,
    subagent_type: str | None = None,
) -> Task:
    """Create a new task. Returns the Task with its generated ID."""
    blocked_by = blockedBy or []
    task_id = _gen_id(task_type)
    grp = group_id or _gen_group_id()

    if _would_create_cycle(task_id, blocked_by):
        raise ValueError(f"Adding blockedBy={blocked_by} would create a dependency cycle")

    task = Task(
        id=task_id, type=task_type, group_id=grp,
        subject=subject, description=description,
        status=_initial_status(blocked_by),
        owner=None, blockedBy=blocked_by,
        subagent_type=subagent_type,
        created_at=time.strftime("%Y-%m-%dT%H:%M:%S"),
    )
    save_task(task)
    return task


def scan_for_task(subagent_type: str) -> Task | None:
    """Find the first Ready task matching the given subagent_type.

    Returns None if no matching task is ready.
    A task is ready if its status is PENDING and all dependencies
    are met (can_start returns True).
    """
    tasks = list_tasks()
    for t in sorted(tasks, key=lambda t: t.id):
        if (t.status == TaskStatus.PENDING
                and t.subagent_type == subagent_type
                and can_start(t.id)):
            return t
    return None


def list_tasks() -> list[Task]:
    """Return all tasks sorted by creation order. Blocks are populated."""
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
    """Claim a pending task. Uses exclusive file lock for atomicity."""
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
    """Mark a task as completed. Auto-unblocks downstream tasks."""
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
    """Release an in_progress task back to pending. Clears owner."""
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
    subagent_type: str | None = None,
) -> Task:
    """Update task fields. Only pending/blocked tasks can be modified."""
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
    if subagent_type is not None:
        task.subagent_type = subagent_type

    save_task(task)
    task.blocks = _compute_blocks(task_id)
    return task


def delete_task(task_id: str) -> None:
    """Delete a pending or blocked task. Cleans up downstream references."""
    _validate_task_id(task_id)
    task = load_task(task_id)
    if task.status == TaskStatus.IN_PROGRESS:
        raise ValueError(f"Task {task_id} is in_progress, release it first before deleting")

    for f in TASKS_DIR.glob("*.json"):
        if not _is_task_file(f) or f.stem == task_id:
            continue
        try:
            other = load_task(f.stem)
            if task_id in other.blockedBy:
                other.blockedBy = [x for x in other.blockedBy if x != task_id]
                if other.status == TaskStatus.BLOCKED:
                    other.status = _initial_status(other.blockedBy)
                save_task(other)
        except Exception:
            continue

    _task_path(task_id).unlink()


def scan_unclaimed_tasks() -> list[Task]:
    """Find pending, unowned tasks with all dependencies completed."""
    return [t for t in list_tasks()
            if t.status == TaskStatus.PENDING and not t.owner and can_start(t.id)]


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
