"""SubAgentPool — 管理子智能体生命周期和 idle loop。"""

from __future__ import annotations

import asyncio
import time
from enum import Enum

from subagents.spec import SubAgentSpec
from subagents.events import PauseExecution
from subagents.runner import SubAgentRunner


class SubAgentStatus(str, Enum):
    IDLE = "idle"
    WORKING = "working"
    PAUSED = "paused"
    TERMINATED = "terminated"


class SubAgentHandle:
    """子智能体运行时句柄。"""

    __slots__ = ("spec", "status", "current_task_id",
                 "dynamic", "started_at", "_runner_ref")

    def __init__(self, spec: SubAgentSpec, dynamic: bool = False):
        self.spec = spec
        self.status = SubAgentStatus.IDLE
        self.current_task_id: str | None = None
        self.dynamic = dynamic
        self.started_at = time.time()
        self._runner_ref: SubAgentRunner | None = None

    @property
    def name(self) -> str:
        return self.spec.name


class SubAgentPool:
    """子智能体池。管理静态常驻和动态临时子智能体。"""

    def __init__(self):
        self._static: dict[str, SubAgentHandle] = {}
        self._dynamic: dict[str, SubAgentHandle] = {}

    def launch(
        self, spec: SubAgentSpec, runner: SubAgentRunner,
        dynamic: bool = False,
    ) -> SubAgentHandle:
        """启动一个子智能体。动态的用完即焚。"""
        handle = SubAgentHandle(spec, dynamic=dynamic)
        handle._runner_ref = runner
        target = self._dynamic if dynamic else self._static
        target[spec.name] = handle
        return handle

    def kill(self, name: str) -> None:
        """停止并移除子智能体。"""
        for pool in (self._static, self._dynamic):
            if name in pool:
                pool.pop(name)
                return

    def pause(self, name: str) -> None:
        """暂停子智能体（权限事件等待裁决）。"""
        for pool in (self._static, self._dynamic):
            if name in pool:
                pool[name].status = SubAgentStatus.PAUSED
                return

    def resume(self, name: str) -> None:
        """恢复子智能体（裁决完成后）。"""
        for pool in (self._static, self._dynamic):
            if name in pool:
                pool[name].status = SubAgentStatus.IDLE
                return

    def get_idle(
        self, subagent_type: str | None = None,
    ) -> list[SubAgentHandle]:
        """返回空闲子智能体列表，可按名称过滤。"""
        all_handles = list(self._static.values()) + list(self._dynamic.values())
        idle = [h for h in all_handles if h.status == SubAgentStatus.IDLE]
        if subagent_type:
            idle = [h for h in idle if h.name == subagent_type]
        return idle

    def get_by_name(self, name: str) -> SubAgentHandle | None:
        return self._static.get(name) or self._dynamic.get(name)

    @property
    def pending_count(self) -> int:
        return sum(
            1 for h in (
                list(self._static.values()) + list(self._dynamic.values())
            ) if h.status == SubAgentStatus.PAUSED
        )


async def idle_loop(
    handle: SubAgentHandle, runner: SubAgentRunner,
    pool: SubAgentPool, poll_interval: int = 3,
) -> None:
    """子智能体轮询循环：扫任务 → 认领 → 执行 → 完成 → 重复。"""
    from task.api import scan_for_task, claim_task, complete_task

    while True:
        if handle.status == SubAgentStatus.TERMINATED:
            return

        if handle.status == SubAgentStatus.IDLE:
            task = scan_for_task(handle.spec.name)
            if task is not None:
                try:
                    claim_result = claim_task(task.id)
                    if claim_result is None:
                        continue  # 被别人抢了
                except Exception:
                    continue

                handle.status = SubAgentStatus.WORKING
                handle.current_task_id = task.id

                try:
                    output = await runner.run(handle.spec, task.description)
                    complete_task(task.id)
                except PauseExecution:
                    handle.status = SubAgentStatus.PAUSED
                    return  # 暂停，等待外部 resolve_event
                except Exception:
                    handle.status = SubAgentStatus.IDLE
                    continue

                handle.status = SubAgentStatus.IDLE
                handle.current_task_id = None

                if handle.dynamic:
                    pool.kill(handle.name)
                    return

        await asyncio.sleep(poll_interval)
