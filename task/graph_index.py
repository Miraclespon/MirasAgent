"""内存 内存中的 — 一次性构建，运行时内存 索引，运行时优先内存查询，磁盘只用于持久化。

核心数据结构:
  _tasks: dict[str, Task]      — 所有任务对象，O(1) 查询
  _blocks: dict[str, set[str]] — 反向索引：task_id → 依赖它的所有下游任务 ID

设计原则:
  - 启动时 build_from_disk() 做一次 O(N) 加载
  - 运行时 get/save/delete/unblock_downstream 全部走内存，零磁盘 IO
  - 磁盘写入仅作为持久化兜底（save/add/delete 内部写磁盘）
  - 多进程安全由 .lock 文件机制保证（claim_task），内存图是本进程内的视图
"""

import threading

from task.models import Task, TaskStatus
from task.store import TASKS_DIR, load_task, save_task, _is_task_file


class TaskGraphIndex:
    """线程安全的任务图内存索引。"""

    def __init__(self):
        self._tasks: dict[str, Task] = {}
        self._blocks: dict[str, set[str]] = {}
        self._lock = threading.RLock()
        self._initialized = False

    # ── 内部构建 ──

    def _rebuild_blocks(self) -> None:
        """从 _tasks 重建反向索引 _blocks。"""
        self._blocks = {tid: set() for tid in self._tasks}
        for task in self._tasks.values():
            for dep_id in task.blockedBy:
                if dep_id in self._blocks:
                    self._blocks[dep_id].add(task.id)

    # ── 公共 API ──

    def build_from_disk(self) -> None:
        """启动时从磁盘加载所有任务，构建图索引。O(N) 一次。"""
        with self._lock:
            self._tasks.clear()
            for f in TASKS_DIR.glob("*.json"):
                if not _is_task_file(f):
                    continue
                try:
                    task = load_task(f.stem)
                    self._tasks[task.id] = task
                except Exception:
                    continue
            self._rebuild_blocks()
            self._initialized = True

    def get(self, task_id: str) -> Task | None:
        """内存查询，O(1)。"""
        return self._tasks.get(task_id)

    def all_tasks(self) -> list[Task]:
        """返回所有任务的副本列表。"""
        with self._lock:
            return list(self._tasks.values())

    def add(self, task: Task) -> None:
        """添加新任务到内存 + 写磁盘。"""
        with self._lock:
            self._tasks[task.id] = task
            save_task(task)
            self._rebuild_blocks()

    def save(self, task: Task) -> None:
        """更新任务：内存 + 写磁盘。"""
        with self._lock:
            self._tasks[task.id] = task
            save_task(task)

    def delete(self, task_id: str) -> None:
        """删除任务：内存 + 删磁盘文件。"""
        with self._lock:
            self._tasks.pop(task_id, None)
            for blocks_set in self._blocks.values():
                blocks_set.discard(task_id)
            self._blocks.pop(task_id, None)
            path = TASKS_DIR / f"{task_id}.json"
            if path.exists():
                path.unlink()

    def blocks(self, task_id: str) -> set[str]:
        """获取 task_id 的所有下游任务 ID（依赖它的人）。O(1)。"""
        return self._blocks.get(task_id, set())

    def unblock_downstream(self, completed_task_id: str) -> list[Task]:
        """解锁下游任务 — O(D) 内存查询，不再全扫磁盘。

        返回被解锁的任务列表（BLOCKED → PENDING）。
        """
        unblocked: list[Task] = []

        with self._lock:
            for downstream_id in self.blocks(completed_task_id):
                task = self.get(downstream_id)
                if task is None or task.status != TaskStatus.BLOCKED:
                    continue

                # 检查所有依赖是否都完成了
                all_deps_done = True
                for dep_id in task.blockedBy:
                    dep = self.get(dep_id)
                    if dep is None or dep.status != TaskStatus.COMPLETED:
                        all_deps_done = False
                        break

                if all_deps_done:
                    task.status = TaskStatus.PENDING
                    self.save(task)
                    unblocked.append(task)

        return unblocked

    @property
    def initialized(self) -> bool:
        return self._initialized


# ── 全局单例 ──

_graph: TaskGraphIndex | None = None
_lock = threading.Lock()


def get_graph() -> TaskGraphIndex:
    """获取全局单例。"""
    global _graph
    if _graph is None:
        with _lock:
            if _graph is None:
                _graph = TaskGraphIndex()
    return _graph
