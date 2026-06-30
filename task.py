import json
import random
import threading
import time
from pathlib import Path

from attr import dataclass, asdict

from config import WORKDIR
from type.task_types import TaskStatus

# ═══ task 模块配置 ═══
TASKS_DIR = WORKDIR / ".tasks"
TASKS_DIR.mkdir(exist_ok=True)

"""
状态机: 两个动作，三个状态
        pending ──claim──→ in_progress ──complete──→ completed
这里的 claim / complete 是动作，pending / in_progress / completed 是状态：

- claim_task: pending → in_progress。设置 owner，开始工作。
- complete_task: in_progress → completed。把任务标记为完成，并解锁下游。
CC 没有 in_progress → pending 的 release 路径。如果 teammate 终止或 shutdown，CC 会把它未完成的任务 unassign（清除 owner），并将 status 重置为 pending，方便其他 agent 重新认领。教学版省略了这一恢复路径。

"""


@dataclass
class Task:
    id: str
    subject: str
    description: str
    status: TaskStatus  # pending | in_progress | completed
    owner: str | None  # Agent 名（多 Agent 场景）
    blockedBy: list[str]  # 依赖的任务 ID 列表


def _task_path(task_id: str) -> Path:
    return TASKS_DIR / f"{task_id}.json"


def load_task(task_id: str) -> Task:
    return Task(**json.loads(_task_path(task_id).read_text()))


def save_task(task: Task):
    _task_path(task.id).write_text(json.dumps(asdict(task), indent=2))


def get_task(task_id: str) -> str:
    task = load_task(task_id)
    return json.dumps(asdict(task), indent=2)


def list_tasks() -> list[Task]:
    return [Task(**json.loads(p.read_text()))
            for p in sorted(TASKS_DIR.glob("task_*.json"))]


def can_start(task_id: str) -> bool:
    """
    一个任务只能在它的 blockedBy 全部 completed 之后才能开始。
    如果依赖文件已被清理（complete_task 会删除），视为已完成。
    """
    task = load_task(task_id)
    for dep_id in task.blockedBy:
        if not _task_path(dep_id).exists():
            continue  # 文件已被清理 = 已完成
        dep = load_task(dep_id)
        if dep.status != TaskStatus.COMPLETED:
            return False
    return True


def scan_unclaimed_tasks() -> list[Task]:
    """Find pending, unowned tasks with all dependencies completed."""
    unclaimed = []
    for f in sorted(TASKS_DIR.glob("task_*.json")):
        task = load_task(f.stem)
        if (task.status == TaskStatus.PENDING
                and not task.owner
                and can_start(task.id)):
            unclaimed.append(task)
    return unclaimed


def claim_task(task_id: str, owner: str = "agent") -> None:
    """
    Agent 开始做一个任务时，调用 claim_task：设置 owner，
    状态从 pending → in_progress。owner 字段记录谁在做这个任务，
    多 Agent 场景下防止重复认领。
    使用排他文件锁（'x' 模式）保证原子性。
    """
    lock_path = _task_path(task_id).with_suffix(".lock")
    try:
        with open(lock_path, "x") as f:
            f.write(owner)
    except FileExistsError:
        raise Exception(f"Task {task_id} is already claimed")
    try:
        task = load_task(task_id)
        # 任务只能从 pending 状态开始
        if task.status != TaskStatus.PENDING:
            raise Exception(f"Task {task_id} is {task.status}, cannot claim")
        # 任务依赖检查，查看前置任务是否完成
        if not can_start(task_id):
            deps = [d for d in task.blockedBy
                    if load_task(d).status != TaskStatus.COMPLETED]
            raise Exception(f"Blocked by: {deps}")
        # 认领任务并更新状态
        task.owner = owner
        task.status = TaskStatus.IN_PROGRESS
        save_task(task)
    finally:
        lock_path.unlink(missing_ok=True)


def complete_task(task_id: str) -> str:
    """设为 completed → 检查下游解锁 → 删文件。"""
    task = load_task(task_id)
    task.status = TaskStatus.COMPLETED
    save_task(task)
    # 检查下游（此时文件还在，can_start 能读到 status=completed）
    unblocked = [t.subject for t in list_tasks()
                 if t.status == TaskStatus.PENDING and t.blockedBy and can_start(t.id)]
    _task_path(task_id).unlink()
    msg = f"Completed {task_id} ({task.subject})"
    if unblocked:
        msg += f"\nUnblocked: {', '.join(unblocked)}"
    return msg


def create_task(subject: str, description: str = "",
                blockedBy: list[str] | None = None) -> Task:
    task = Task(
        id=f"task_{int(time.time())}_{random.randint(0, 9999):04d}",
        subject=subject,
        description=description,
        status=TaskStatus.PENDING,
        owner=None,
        blockedBy=blockedBy or [],
    )
    save_task(task)
    return task


# ------------------------------------------------------------
#                       后台运行

# background task runtime state
_bg_counter = 0
background_tasks: dict[str, dict] = {}   # bg_id → {tool_use_id, command, status}
background_results: dict[str, str] = {}   # bg_id → output
background_lock = threading.Lock()


def is_slow_operation(tool_name: str, tool_input: dict) -> bool:
    """Fallback heuristic: commands likely to take > 30s."""
    if tool_name != "bash":
        return False
    cmd = tool_input.get("command", "").lower()
    slow_keywords = ["install", "build", "test", "deploy", "compile",
                     "docker build", "pip install", "npm install",
                     "cargo build", "pytest", "make"]
    return any(kw in cmd for kw in slow_keywords)


def should_run_background(tool_name: str, tool_input: dict) -> bool:
    """Model explicit request takes priority; fallback to heuristic."""
    if tool_input.get("run_in_background"):
        return True
    return is_slow_operation(tool_name, tool_input)


def start_background_task(block) -> str:
    """Run tool in a daemon thread. Returns background task ID."""
    global _bg_counter
    _bg_counter += 1
    bg_id = f"bg_{_bg_counter:04d}"

    def worker():
        from tools import ToolManager
        mgr = ToolManager()
        result = mgr.execute_tool(block.name, **block.input)
        with background_lock:
            background_tasks[bg_id]["status"] = TaskStatus.COMPLETED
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
    """Collect completed results as task_notification messages."""
    with background_lock:
        ready_ids = [bid for bid, task in background_tasks.items()
                     if task["status"] == TaskStatus.COMPLETED]
    notifications = []
    for bg_id in ready_ids:
        with background_lock:
            task = background_tasks.pop(bg_id)
            output = background_results.pop(bg_id, "")
        notifications.append(
            f"<task_notification>\n"
            f"  <task_id>{bg_id}</task_id>\n"
            f"  <status>completed</status>\n"
            f"  <command>{task['command']}</command>\n"
            f"  <summary>{output[:200]}</summary>\n"
            f"</task_notification>")
    return notifications
