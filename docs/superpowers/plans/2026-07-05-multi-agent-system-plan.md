# Multi-Agent 协作体系 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 实现静态注册池 + 动态创建 + DAG 任务自动调度，替代旧的线程文件收件箱方案。

**Architecture:** SubAgentPool 管理子智能体生命周期（idle loop 轮询任务板），SubagentTool 支持静态（subagent_type）和动态（name+system_prompt）两种模式，Task 模型加 subagent_type 字段实现类型匹配。

**Tech Stack:** Python, asyncio, dataclasses, threading

---

## 文件清单

| 操作 | 文件 | 职责 |
|------|------|------|
| 修改 | `task/models.py` | Task 加 subagent_type |
| 修改 | `task/store.py` | save_task 保留新字段 |
| 修改 | `task/api.py` | create_task 加参数 + scan_for_task |
| 修改 | `tools/task.py` | CreateTaskTool 加 subagent_type |
| 创建 | `subagents/pool.py` | SubAgentPool + SubAgentHandle + idle loop |
| 修改 | `subagents/__init__.py` | 公开 pool API |
| 修改 | `tools/subagent.py` | 混合模式（静态+动态） |
| 修改 | `prompt/sections/task.py` | 渲染 subagent_type |

---

### Task 1: Add `subagent_type` to Task model

**Files:**
- Modify: `task/models.py`

- [ ] **Step 1: Add the field**

In `Task` dataclass, add after `blockedBy` (line 32):

```python
    subagent_type: str | None = None  # 由哪种子智能体执行，None=主智能体手动执行
```

The Task dataclass becomes:

```python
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
    blocks: list[str] = field(default_factory=list)
    subagent_type: str | None = None
```

- [ ] **Step 2: Verify syntax**

```bash
python -c "from task.models import Task, TaskType, TaskStatus; t = Task(id='t1', type=TaskType.GENERAL, group_id='g1', subject='test', description='', status=TaskStatus.PENDING, owner=None, blockedBy=[], created_at='2026-07-05T00:00:00', subagent_type='foo'); print(f'subagent_type={t.subagent_type}')"
```

- [ ] **Step 3: Commit**

```bash
git add task/models.py
git commit -m "feat: add subagent_type field to Task model"
```

---

### Task 2: Update `task/api.py` — create_task + scan_for_task

**Files:**
- Modify: `task/api.py`

- [ ] **Step 1: Add `subagent_type` parameter to create_task**

Change the function signature (line 14) from:

```python
def create_task(
    subject: str,
    description: str = "",
    task_type: TaskType = TaskType.GENERAL,
    blockedBy: list[str] | None = None,
    group_id: str | None = None,
) -> Task:
```

to:

```python
def create_task(
    subject: str,
    description: str = "",
    task_type: TaskType = TaskType.GENERAL,
    blockedBy: list[str] | None = None,
    group_id: str | None = None,
    subagent_type: str | None = None,
) -> Task:
```

And in the Task constructor call (line 29), add `subagent_type=subagent_type`.

- [ ] **Step 2: Add `scan_for_task` function**

Add after `create_task`:

```python
def scan_for_task(subagent_type: str) -> Task | None:
    """Find the first Ready task matching the given subagent_type.
    Returns None if no matching task is ready.
    A task is ready if its status is PENDING and all dependencies are met
    (can_start returns True).
    """
    from .graph import can_start
    tasks = list_tasks()
    for t in sorted(tasks, key=lambda t: t.id):
        if t.status == "pending" and t.subagent_type == subagent_type:
            if can_start(t.id):
                return t
    return None
```

- [ ] **Step 3: Verify**

```bash
python -c "
from subagents import init_subagents, SubAgentSpec
init_subagents([])
from task.api import create_task, scan_for_task
t = create_task(subject='test scan', subagent_type='test_helper')
print(f'created {t.id} with subagent_type={t.subagent_type}')
found = scan_for_task('test_helper')
assert found is not None
assert found.id == t.id
print(f'scan_for_task found {found.id}')
"
```

- [ ] **Step 4: Commit**

```bash
git add task/api.py
git commit -m "feat: add subagent_type to create_task, add scan_for_task"
```

---

### Task 3: Update `tools/task.py` — CreateTaskTool adds subagent_type param

**Files:**
- Modify: `tools/task.py`

- [ ] **Step 1: Add subagent_type to CreateTaskArgs**

Find `class CreateTaskArgs(BaseModel)` and add a field:

```python
    subagent_type: str | None = Field(
        default=None,
        description="由哪种子智能体自动执行，不填则由主智能体手动执行"
    )
```

- [ ] **Step 2: Pass subagent_type through execute()**

In `CreateTaskTool.execute()`, add `subagent_type` parameter:

```python
    def execute(
        self, subject: str, description: str = "",
        type: str = "t", blockedBy: list[str] | None = None,
        group_id: str | None = None,
        subagent_type: str | None = None,
    ) -> ToolResult:
```

And add it to the `create_task(...)` call.

- [ ] **Step 3: Verify**

```bash
python -c "import ast; ast.parse(open('tools/task.py').read()); print('OK')"
```

- [ ] **Step 4: Commit**

```bash
git add tools/task.py
git commit -m "feat: add subagent_type param to CreateTaskTool"
```

---

### Task 4: Create `subagents/pool.py`

**Files:**
- Create: `subagents/pool.py`

- [ ] **Step 1: Write the file**

```python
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
```

- [ ] **Step 2: Verify syntax**

```bash
python -c "import ast; ast.parse(open('subagents/pool.py').read()); print('OK')"
```

- [ ] **Step 3: Commit**

```bash
git add subagents/pool.py
git commit -m "feat: add SubAgentPool, SubAgentHandle, and idle_loop"
```

---

### Task 5: Update `subagents/__init__.py`

**Files:**
- Modify: `subagents/__init__.py`

- [ ] **Step 1: Add pool init and exports**

Add after `from subagents.runner import SubAgentRunner`:

```python
from subagents.pool import SubAgentPool, SubAgentHandle, SubAgentStatus, idle_loop
```

Add module-level pool variable:

```python
_pool: SubAgentPool | None = None
```

After `init_subagents()`, add pool initialization:

```python
def init_subagents(specs: list[SubAgentSpec]) -> None:
    global _registry, _runner, _pool
    _registry = SubAgentRegistry()
    for spec in specs:
        _registry.register(spec)
    _runner = SubAgentRunner()
    _pool = SubAgentPool()
    # 静态池：启动所有注册的子智能体
    for spec in specs:
        handle = _pool.launch(spec, _runner, dynamic=False)
        # 启动 idle loop 线程
        import threading
        t = threading.Thread(
            target=lambda h=handle: asyncio.run(
                idle_loop(h, _runner, _pool)
            ),
            daemon=True, name=f"subagent-{spec.name}",
        )
        t.start()


def get_pool() -> SubAgentPool | None:
    return _pool
```

- [ ] **Step 2: Verify**

```bash
python -c "import ast; ast.parse(open('subagents/__init__.py').read()); print('OK')"
```

- [ ] **Step 3: Commit**

```bash
git add subagents/__init__.py
git commit -m "feat: integrate SubAgentPool into init_subagents"
```

---

### Task 6: Update `tools/subagent.py` — hybrid mode

**Files:**
- Modify: `tools/subagent.py`

- [ ] **Step 1: Rewrite SubagentArgs for hybrid mode**

Replace the current `SubagentArgs` with:

```python
class SubagentArgs(BaseModel):
    # ── 静态模式 ──
    subagent_type: str | None = Field(
        default=None,
        description="注册表里的子智能体名称，从 <available_subagents> 列表中选择"
    )
    # ── 动态模式 ──
    name: str | None = Field(
        default=None,
        description="动态创建：临时子智能体的名称"
    )
    system_prompt: str | None = Field(
        default=None,
        description="动态创建：子智能体的系统提示词"
    )
    tools: list[str] | None = Field(
        default=None,
        description="动态创建：可用工具名列表"
    )
    max_risk: int | None = Field(
        default=None,
        description="动态创建：权限上限，默认 2"
    )
    # ── 共用 ──
    description: str = Field(
        description="交给子智能体的任务描述"
    )
```

- [ ] **Step 2: Rewrite validate_args for hybrid mode**

```python
    def validate_args(self, **kwargs) -> str | None:
        subagent_type = kwargs.get("subagent_type", "").strip() if kwargs.get("subagent_type") else ""
        name = kwargs.get("name", "").strip() if kwargs.get("name") else ""
        system_prompt = kwargs.get("system_prompt", "").strip() if kwargs.get("system_prompt") else ""
        desc = kwargs.get("description", "").strip()

        if not desc:
            return "description is required and must not be empty"
        if len(desc) > 5000:
            return f"description too long ({len(desc)} chars, max 5000)"
        if not subagent_type and not (name and system_prompt):
            return "Must provide either subagent_type (static) or name+system_prompt (dynamic)"
        return None
```

- [ ] **Step 3: Rewrite execute for hybrid mode**

```python
    def execute(
        self, description: str,
        subagent_type: str | None = None,
        name: str | None = None,
        system_prompt: str | None = None,
        tools: list[str] | None = None,
        max_risk: int | None = None,
    ) -> ToolResult:
        from subagents import get_registry, get_runner, get_pool
        from subagents.events import PauseExecution
        from subagents.spec import SubAgentSpec as Spec

        registry = get_registry()
        runner = get_runner()
        pool = get_pool()

        if runner is None or pool is None:
            return ToolResult.fail("Sub-agent system not initialized.")

        # 判断模式
        if subagent_type:
            try:
                spec = registry.get(subagent_type)
            except KeyError as e:
                return ToolResult.fail(str(e))
        elif name and system_prompt:
            spec = Spec(
                name=name,
                description="",
                system_prompt=system_prompt,
                tools=tools or ["grep", "glob", "read_file"],
                max_risk=max_risk or 2,
            )
        else:
            return ToolResult.fail(
                "Must provide either subagent_type or name+system_prompt"
            )

        # 动态模式：注册临时 spec 到池
        is_dynamic = not bool(subagent_type)
        handle = pool.launch(spec, runner, dynamic=is_dynamic)

        try:
            output = asyncio.run(runner.run(spec, description))
            if is_dynamic:
                pool.kill(handle.name)
            return ToolResult.success(output)
        except PauseExecution as pause:
            from utils.utils import create_xml
            lines = [
                f"event_id: {pause.event_id}",
                f"event_type: {pause.event_type}",
                f"subagent: {spec.name}",
                f"tool: {pause.payload.get('tool')}",
                f"args: {pause.payload.get('args')}",
                f"risk_level: L{pause.payload.get('risk_level')}",
                f"max_risk: L{pause.payload.get('max_risk')}",
            ]
            paused_xml = create_xml("subagent_paused", lines=lines)
            instruction = (
                f"Call resolve_event(event_id=\"{pause.event_id}\", "
                f"approved=True/False, reason=\"...\") "
                f"to approve or deny this operation."
            )
            return ToolResult.success(f"{paused_xml}\n{instruction}")
        except Exception as e:
            if is_dynamic:
                pool.kill(handle.name)
            return ToolResult.fail(f"Subagent error: {e}")
```

- [ ] **Step 4: Verify syntax**

```bash
python -c "import ast; ast.parse(open('tools/subagent.py').read()); print('OK')"
```

- [ ] **Step 5: Commit**

```bash
git add tools/subagent.py
git commit -m "feat: hybrid mode for SubagentTool (static + dynamic)"
```

---

### Task 7: Update `prompt/sections/task.py` — render subagent_type

**Files:**
- Modify: `prompt/sections/task.py`

- [ ] **Step 1: Add subagent_type to task card rendering**

Find where each task card line is built (the `● t1: subject` line). Add `[subagent_type]` suffix:

When rendering a task line, append `[t.subagent_type]` if set:

```python
    line = f"  {icon} {t.id}: {t.subject}"
    if t.subagent_type:
        line += f"  [{t.subagent_type}]"
    if t.blockedBy:
        line += f" (blockedBy: {', '.join(t.blockedBy)})"
```

- [ ] **Step 2: Verify syntax**

```bash
python -c "import ast; ast.parse(open('prompt/sections/task.py').read()); print('OK')"
```

- [ ] **Step 3: Commit**

```bash
git add prompt/sections/task.py
git commit -m "feat: render subagent_type in task board"
```

---

### Task 8: Integration verification

**Files:**
- None (verification only)

- [ ] **Step 1: Full import chain**

```bash
python -c "
from subagents import init_subagents, SubAgentSpec, get_registry, get_runner, get_pool
from subagents.pool import SubAgentPool, SubAgentHandle, SubAgentStatus, idle_loop
from task.api import create_task, scan_for_task
from task.models import Task, TaskType, TaskStatus
from tools.subagent import SubagentTool
from tools.task import CreateTaskTool
print('All imports OK')
"
```

- [ ] **Step 2: scan_for_task with empty pool**

```bash
python -c "
from subagents import init_subagents, SubAgentSpec
init_subagents([])
from task.api import create_task, scan_for_task
t = create_task(subject='test', subagent_type='helper')
assert t.subagent_type == 'helper'
found = scan_for_task('helper')
assert found is not None
none_found = scan_for_task('nonexistent')
assert none_found is None
print('scan_for_task OK')
"
```

- [ ] **Step 3: Hybrid subagent tool validation**

```bash
python -c "
from subagents import init_subagents, SubAgentSpec
spec = SubAgentSpec(name='test_helper', description='test', system_prompt='You are a test helper.')
init_subagents([spec])
from tools.subagent import SubagentTool
tool = SubagentTool()
# Test: missing both modes
r = tool.execute(description='test')
assert 'either subagent_type or name+system_prompt' in str(r.result).lower()
print('Validation OK')
"
```
```

