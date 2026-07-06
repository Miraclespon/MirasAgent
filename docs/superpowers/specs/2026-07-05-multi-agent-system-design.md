# Multi-Agent 协作体系设计

## 概述

重构 multi-agent 系统为三层架构：静态注册池 + 动态创建 + DAG 任务自动调度。子智能体自动认领匹配类型的任务并执行，主智能体只负责拆解任务和最终验收。替代旧的线程+文件收件箱方案。

## 架构总览

```
启动时:
  init_subagents([specs]) → 静态池拉起所有子智能体 idle loop

运行时:
  LLM 创建任务(subagent_type) → 任务进 DAG
  子智能体 idle loop 扫到匹配任务 → claim → runner.run()
  完成 → complete_task → 自动解锁下游
  权限问题 → PauseExecution → resolve_event → 恢复
  LLM 动态创建 → subagent(name=..., system_prompt=...)
            → 临时子智能体执行一次 → 销毁

结束时:
  主智能体检收所有任务完成 → finish gate 通过 → 返回
```

## 各模块设计

### 1. `subagents/pool.py` — SubAgentPool + SubAgentHandle + idle loop

```python
class SubAgentStatus(str, Enum):
    IDLE = "idle"
    WORKING = "working"
    PAUSED = "paused"
    TERMINATED = "terminated"

@dataclass
class SubAgentHandle:
    spec: SubAgentSpec
    status: SubAgentStatus
    current_task_id: str | None
    dynamic: bool                          # 动态创建=用完即焚
    started_at: float

class SubAgentPool:
    _static: dict[str, SubAgentHandle]     # 常驻
    _dynamic: dict[str, SubAgentHandle]    # 临时

    def launch(self, spec, dynamic=False) -> SubAgentHandle
    def kill(self, name) -> None
    def get_idle(self, subagent_type=None) -> list[SubAgentHandle]
    def pause(self, name) -> None          # 暂停（权限事件）
    def resume(self, name) -> None         # 恢复
```

**idle loop 逻辑**：

```python
async def idle_loop(handle, runner, pool):
    while True:
        if handle.status == IDLE:
            task = scan_for_task(subagent_type=handle.spec.name)
            if task:
                claim_task(task.id)
                handle.status = WORKING
                handle.current_task_id = task.id
                try:
                    result = await runner.run(handle.spec, task.description)
                    complete_task(task.id)
                except PauseExecution:
                    handle.status = PAUSED
                    # 等待外部 resolve_event → pool.resume()
                handle.status = IDLE
                handle.current_task_id = None
                if handle.dynamic:
                    pool.kill(handle.name)
                    return
        await asyncio.sleep(3)
```

### 2. `tools/subagent.py` — 混合模式

合并静态和动态到同一个工具：

参数：

| 参数 | 必填 | 说明 |
|------|:---:|------|
| `description` | 是 | 任务描述（共用） |
| `subagent_type` | 否 | 静态模式：注册表里的名称 |
| `name` | 否 | 动态模式：临时子智能体名称 |
| `system_prompt` | 否 | 动态模式：系统提示词 |
| `tools` | 否 | 动态模式：可用工具列表 |
| `max_risk` | 否 | 动态模式：权限上限 |

逻辑：`subagent_type` 非空 → 查注册表；`name` + `system_prompt` 非空 → 动态创建临时 spec。两样都不满足 → 参数错误。

动态创建的 spec 不进注册表，`launch(dynamic=True)` → 执行完一个任务后自动 kill。

### 3. `task/models.py` — Task 加字段

```python
@dataclass
class Task:
    # ... 现有字段 ...
    subagent_type: str | None = None  # 由哪种子智能体执行
```

### 4. `prompt/sections/task.py` — 渲染 subagent_type

任务板渲染时显示：

```
<Ready>
  ● t1: 分析错误日志 [file_researcher]
  ● t2: 编写修复代码 [code_writer] (blockedBy: t1)
</Ready>
```

### 5. `task/api.py` — create_task 加参数

`create_task(subject, description, subagent_type=None, blocked_by=None)` — 新增 `subagent_type` 参数。

### 6. `scan_for_task()` — 新增函数

扫描 `<Ready>` 中匹配 `subagent_type` 的任务。ID 排序，先创建先得。

## 并发效果

假设池里有 `file_researcher` 和 `code_writer` 各一个：

```
t1: 分析日志 [file_researcher]         ← researcher 认领
t2: 写修复代码 [code_writer] (→t1)     ← 被 t1 阻塞
t3: 写测试 [code_writer] (→t2)         ← 被 t2 阻塞

researcher 完成 t1 → complete → 自动解锁 t2
→ code_writer 下一轮扫到 t2 → claim → 执行
→ 此时 researcher 空闲但 t3 需等 t2 完成
→ 无需主智能体参与调度
```

## 文件清单

| 操作 | 文件 | 职责 |
|------|------|------|
| 创建 | `subagents/pool.py` | SubAgentPool + SubAgentHandle + idle loop |
| 修改 | `subagents/__init__.py` | 公开 pool API |
| 修改 | `tools/subagent.py` | 混合模式（静态+动态） |
| 修改 | `task/models.py` | Task 加 subagent_type |
| 修改 | `task/api.py` | create_task 加参数 |
| 修改 | `task/store.py` | 读写 subagent_type |
| 修改 | `prompt/sections/task.py` | 渲染 subagent_type |
| 废弃 | `multi_agent.py` | 旧线程收件箱方案 |
| 废弃 | `subagent.py` | 旧同步 for 循环 |
| 废弃 | `tools/multi_agent.py` | 旧多智能体工具 |

## 与现有 event bus 的关系

不变。SubAgentPool 的 handle 暂停/恢复直接对接现有的 PauseExecution + EventBus。`idle_loop` 中捕获 PauseExecution → status=PAUSED → 等待 resolve_event 调用 pool.resume()。
