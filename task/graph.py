"""Graph operations: blocks computation, cycle detection, auto-unblock."""

import json
from task.models import Task, TaskStatus
from task.store import TASKS_DIR, _is_task_file, load_task, save_task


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
    index: dict[str, list[str]] = {t.id: [] for t in tasks}
    for t in tasks:
        for dep_id in t.blockedBy:
            if dep_id in index:
                index[dep_id].append(t.id)
    for t in tasks:
        t.blocks = index[t.id]
    return tasks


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


def _initial_status(blocked_by: list[str]) -> TaskStatus:
    """Determine initial status based on dependencies.
    Returns PENDING if all deps are completed (or no deps), BLOCKED otherwise.
    """
    if not blocked_by:
        return TaskStatus.PENDING
    for dep_id in blocked_by:
        dep_path = TASKS_DIR / f"{dep_id}.json"
        if not dep_path.exists():
            continue
        try:
            dep = load_task(dep_id)
            if dep.status != TaskStatus.COMPLETED:
                return TaskStatus.BLOCKED
        except Exception:
            continue
    return TaskStatus.PENDING


def _unblock_downstream(completed_task_id: str) -> list[Task]:
    """After completing a task, auto-transition unblocked downstream tasks."""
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
            if _initial_status(task.blockedBy) == TaskStatus.PENDING:
                task.status = TaskStatus.PENDING
                save_task(task)
                unblocked.append(task)
        except Exception:
            continue
    return unblocked
