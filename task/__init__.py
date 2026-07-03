"""Task DAG engine — topology-driven task management."""

from task.models import Task, TaskType, TaskStatus, _validate_task_id
from task.store import (
    TASKS_DIR, _task_path, _is_task_file, load_task, save_task,
    _gen_id, _gen_group_id,
)
from task.graph import (
    _compute_blocks, _enrich_blocks, _would_create_cycle,
    _initial_status, _unblock_downstream,
)
from task.api import (
    create_task, list_tasks, get_task,
    claim_task, complete_task, release_task,
    update_task, delete_task,
    scan_unclaimed_tasks, can_start,
    all_completed, pending_tasks_summary, cleanup_completed,
)
from task.bg import (
    is_slow_operation, should_run_background,
    start_background_task, collect_background_results,
    background_tasks, background_results, background_lock,
)
