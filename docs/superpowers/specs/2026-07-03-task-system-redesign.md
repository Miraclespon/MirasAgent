# 任务系统重构 设计文档

## 概述

当前任务系统存在三个核心问题：
- **A（拆解）**：Agent 拆解任务粒度不合理，过细或过粗
- **B（丢失）**：Agent 完成小任务后不再执行后续，需用户推动
- **C（依赖）**：LLM 幻觉导致错误/不存在的 task ID，循环依赖无法检测

解决思路：**拓扑驱动执行**。框架负责"什么是合法的"，Agent 只负责"合法集合里选哪个 + 怎么做"。

---

## 1. 任务类型 (TaskType)

```python
class TaskType(str, Enum):
    GENERAL = "t"     # 普通任务
    BASH = "b"        # bash 后台任务
    AGENT = "a"       # agent/teammate 任务
    # 未来扩展：REVIEW = "r", DEPLOY = "d" ...
```

## 2. 任务状态 (TaskStatus)

当前已有定义在 `type/task_types.py`，保留：

```python
class TaskStatus(str, Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"
    COMPLETED = "completed"
```

---

## 3. 数据结构

```python
@dataclass
class Task:
    id: str                  # "t1", "b2", "a1" — {prefix}{seq}
    type: TaskType           # 任务类型
    group_id: str            # 同一批拆解共享，格式 grp_{timestamp}_{random}
    subject: str             # 简短标题
    description: str         # 详细描述 + 验收标准
    status: TaskStatus       # pending | in_progress | blocked | completed
    owner: str | None        # 认领者
    blockedBy: list[str]     # 上游依赖
    blocks: list[str]        # 下游任务（镜像维护）
    created_at: str          # ISO 时间戳

    # JSON 文件中不存储 blocks，它在加载时从 blockedBy 计算得出。
    # 存储结构保持不变，blocks 仅运行时计算。
```

### 3.1 ID 生成

```
格式：{prefix}{递增序号}
示例：t1, t2, b1, a1, a2

每种 TaskType 独立序号空间 + highwatermark 防重用：
  .tasks/
    t_highwatermark   → 记录 GENERAL 类型曾分配的最高序号
    b_highwatermark   → 记录 BASH 类型曾分配的最高序号
    a_highwatermark   → 记录 AGENT 类型曾分配的最高序号
```

### 3.2 group_id 生成

```python
group_id = f"grp_{int(time.time())}_{random.randint(0, 9999):04d}"
```

每次 `create_task` 如果不指定现有 group_id，自动新建。

### 3.3 blocks 计算

`blocks` 不在 JSON 中存储，加载时计算：

```python
def _compute_blocks(task_id: str, all_tasks: list[Task]) -> list[str]:
    """哪些任务的 blockedBy 包含此 task_id"""
    return [t.id for t in all_tasks if task_id in t.blockedBy]
```

---

## 核心

**框架负责"什么是合法的"，Agent 只负责"合法集合里选哪个"**。

具体来说：

- 每轮对话开始，框架自动往系统提示词注入一个 `<TaskBoard>`，分三个区域：`<Ready>`（可认领）、`<Blocked>`（等待依赖）、`<InProgress>`（执行中）
- Agent **只能**从 `<Ready>` 里选任务，用 `claim_task` 认领
- 完成后必须 `complete_task`，框架自动解锁下游
- Agent 想结束回合时，框架检查是否有活任务，有就拒绝结束

这样 Agent 的决策空间被约束在合法范围内，不会跳过任务，也不会重复执行。

## 4. 状态机

```
创建任务
    │
    ├─ blockedBy 为空 或 依赖全部 completed → pending
    └─ 依赖未满足 → blocked
                         │
                         │ 上游全部完成（系统自动）
                         ▼
                      pending ──────────────┐
                         │                  │
                     claim_task             │ release_task
                         │                  │
                         ▼                  │
                    in_progress ────────────┘
                         │
                     complete_task
                         │
                         ▼
                     completed
```

### 4.1 环检测

`create_task` 和 `update_task` 修改 `blockedBy` 时，做 BFS/DFS 检测：如果新依赖路径中能找到当前任务自身 → 拒绝创建。

### 4.2 自动解锁

`complete_task` 完成后，扫描所有 `blocked` 任务：
- 如果某个 `blocked` 任务的所有上游依赖都 `completed` → 自动 `blocked → pending`

---

## 5. 任务看板（系统注入）

每轮 system prompt 固定位置注入，不被对话历史冲刷。使用 `create_xml` 包装：

```xml
<TaskBoard>
  <Ready>
    <Task>
      <ID>t2</ID>
      <Subject>设计数据库 Schema</Subject>
      <Description>创建 users 表的 SQL 定义</Description>
    </Task>
    <Task>
      <ID>t4</ID>
      <Subject>编写 README</Subject>
      <Description>包含安装说明和运行方法</Description>
    </Task>
  </Ready>
  <Blocked>
    <Task>
      <ID>t3</ID>
      <Subject>实现 API 接口</Subject>
      <BlockedBy>t2</BlockedBy>
    </Task>
  </Blocked>
  <InProgress>
    <Task>
      <ID>t1</ID>
      <Subject>初始化项目结构</Subject>
      <Owner>agent</Owner>
    </Task>
  </InProgress>
</TaskBoard>
```

## 6. 执行协议（system prompt 注入）

```
## 任务执行协议（必须遵守）

1. 查看 <TaskBoard> 中的 <Ready> 区域，这些是当前可执行的任务
2. 从 Ready 中选择恰好一个任务，调用 claim_task 认领
3. 完成该任务后调用 complete_task，再选择下一个
4. 不得同时持有多个 in_progress 任务
5. 如果当前任务无法继续，调用 release_task 释放
6. 如果请求复杂，先用 create_task 拆解为子任务（3-7 个为宜）
7. 所有任务完成后调用 submit_result 结束
```

## 7. 硬性门控

> **1. 环检测（BFS）**
>
> `create_task` 和 `update_task` 修改 `blockedBy` 时，做 BFS 遍历：从新依赖出发沿 `blockedBy` 链走，如果走回自己就说明有环，直接拒绝。
>
> **2. 级联解锁**
>
> `complete_task(t1)` 完成后，通过反向索引找到所有依赖 t1 的任务，检查它们的依赖是否全部满足，满足就自动 `BLOCKED → PENDING`。这保证了 DAG 的流转不需要 Agent 手动管理。
>
> **3. 内存图索引**
>
> 原来每次 `complete_task` 都全扫磁盘 O(N) 找下游。我加了一层 `TaskGraphIndex`：启动时一次性加载所有任务到内存，构建 `_tasks`（id→对象）和 `_blocks`（id→下游集合）双索引。运行时 `complete_task` 解锁下游从 O(N) 降到 O(D)，D 是直接依赖该任务的数量。
>
> **4. 多 Agent 互斥**
>
> `claim_task` 用 `.lock` 文件做排他创建，保证两个 Agent 不能同时认领同一个任务。
>
> **5. Finish Gate**
>
> Agent 想结束回合时（`stop_reason != tool_use`），框架检查是否有未完成的任务。如果有，注入一条提示消息强制 Agent 继续工作。这解决了"做到一半就停"的问题。

---

## 8. 工具 API

### 8.1 create_task（修改）

```
create_task(
    subject: str,            # 任务标题
    description: str = "",   # 详细描述
    type: str = "t",         # 任务类型 (t/b/a)
    blockedBy: list[str] = [], # 上游依赖
    group_id: str | None = None, # 不指定则自动新建
)
```

行为：
- 生成 ID（{prefix}{seq}），更新对应 highwatermark
- 如果 `blockedBy` 中所有依赖均 completed → status=pending，否则 status=blocked
- `blocks` 运行时计算，无需额外写入。创建时仅设置自己的 `blockedBy`
- 环检测：BFS 检查 back-edge

### 8.2 list_tasks（保留）

保留为 tool，供 LLM 主动刷新。同时系统每轮自动注入看板，LLM 无需频繁调用。

### 8.3 get_task（不变）

### 8.4 claim_task（修改）

```
claim_task(task_id: str)
```

硬校验：
- status 必须为 `pending`
- 所有 `blockedBy` 任务均为 `completed`
- 其他 Agent 未持有

通过后：`status = in_progress`, `owner = "agent"`

### 8.5 complete_task（修改）

```
complete_task(task_id: str)
```

行为：
- `status = completed`，文件保留
- 扫描所有任务：如有 blocked 任务的依赖全部满足 → 自动 `blocked → pending`
- 返回解锁的下游任务列表

### 8.6 release_task（新增）

```
release_task(task_id: str)
```

行为：
- `in_progress → pending`，清除 owner
- 只有当前 owner 才能释放

### 8.7 update_task（新增）

```
update_task(
    task_id: str,
    subject: str | None = None,
    description: str | None = None,
    blockedBy: list[str] | None = None,
)
```

行为：
- 只能修改 `pending` 或 `blocked` 状态的任务
- 修改 `blockedBy` 时：环检测 + 重新判定 status
- `in_progress` 的任务不能修改（需先 release）

### 8.8 delete_task（新增）

```
delete_task(task_id: str)
```

行为：
- 只能删除 `pending` 或 `blocked` 状态的任务
- 删除后清理上下游引用

---

## 9. 文件存储

```
.tasks/
    t1.json              # {"id":"t1","type":"t","group_id":"grp_...","subject":"...","status":"pending",...}
    t2.json
    b1.json
    t_highwatermark      # 内容："3"
    b_highwatermark      # 内容："1"
    a_highwatermark      # 内容："0"
```

### 9.1 原子认领锁

保留现有 `.lock` 文件机制（`x` 模式排他创建），防止多 Agent 同时认领。

---

## 10. 不变内容

- `type/task_types.py`：TaskStatus 保留
- `tools/todo_write.py`：独立于本系统，保留不变（TodoWrite 用于向用户展示，Task 用于 DAG 执行）
- 后台 bash 任务逻辑：从 `task.py` 分离到独立模块，不在此次重构范围

---

## 11. 文件变更清单

| 文件 | 变更 |
|------|------|
| `type/task_types.py` | 新增 `TaskType` 枚举，`TaskStatus` 保留 |
| `task.py` | 重写：新数据结构、ID 生成、highwatermark、环检测、自动解锁、finish 验证逻辑 |
| `tools/task.py` | 更新 5 个现有工具 + 新增 `release_task`/`update_task`/`delete_task` 3 个工具 |
| `utils/utils.py` | 新增 `compute_blocks()` 辅助函数 |
| `config.py` | 新增 `TASKS_DIR` 配置项 |
| `main.py` | 每轮注入任务看板 + finish 门控检查 |
| `prompt/sections/tasks.py` | 新文件：任务看板生成 + 执行协议注入 |
| `tasks_bg.py` | 新文件：从 `task.py` 分离后台 bash 任务逻辑（不在此次范围，仅预留） |

---

## 12. 不做的事

- 不做跨会话任务持久化（会话结束 .tasks/ 清空）
- 不做多 Agent 协作（单 Agent 场景，但保留 owner 字段）
- 后台 bash 任务模块分离（另开重构）
- TodoWrite 不做任何调整
- 不做自动任务优先级排序（Agent 自行从 Ready 中选择）

---

## 13. 内存图索引优化

### 13.1 问题

原有实现中，`complete_task`、`list_tasks`、`delete_task` 等操作每次都全量扫描 `.tasks/*.json`：

```python
# 旧代码 — 每次 complete_task 都 O(N) 磁盘 IO
def _unblock_downstream(completed_task_id: str) -> list[Task]:
    for f in TASKS_DIR.glob("*.json"):       # O(N) glob
        task = load_task(f.stem)             # O(1) JSON 读取，N 次
        ...
```

当任务数增长时，磁盘 IO 成为瓶颈。

### 13.2 方案：启动加载 + 内存索引

新增 `task/graph_index.py`，实现 `TaskGraphIndex` 类：

- **启动时** `build_from_disk()` 一次性 O(N) 加载所有任务到内存
- **运行时** 所有查询走内存，磁盘只做持久化兜底
- **反向索引** `_blocks: dict[str, set[str]]` 让 `unblock_downstream` 从 O(N) 降到 O(D)

### 13.3 核心数据结构

```python
class TaskGraphIndex:
    _tasks: dict[str, Task]        # task_id → Task 对象，O(1) 查询
    _blocks: dict[str, set[str]]   # task_id → 依赖它的所有下游任务 ID（反向索引）
    _lock: threading.RLock         # 线程安全
    _initialized: bool             # 是否已从磁盘加载
```

### 13.4 API 方法

| 方法 | 复杂度 | 说明 |
|------|--------|------|
| `build_from_disk()` | O(N) 一次 | 启动时加载所有任务 + 构建反向索引 |
| `get(task_id)` | O(1) | 内存查询 |
| `all_tasks()` | O(1) | 返回内存列表副本 |
| `add(task)` | O(N) | 写内存 + 写磁盘 + 重建反向索引 |
| `save(task)` | O(1) | 更新内存 + 写磁盘 |
| `delete(task_id)` | O(D) | 删内存 + 删磁盘 + 清理反向索引 |
| `blocks(task_id)` | O(1) | 查反向索引 |
| `unblock_downstream(id)` | O(D) | 只查反向索引，不再全扫磁盘 |

D = 依赖了该任务的下游任务数，通常远小于 N。

### 13.5 改动文件

| 文件 | 变更 |
|------|------|
| `task/graph_index.py` | **新增**：TaskGraphIndex 类 + 全局单例 `get_graph()` |
| `task/api.py` | **重写**：所有 API 路由到 graph index，移除直接磁盘 glob |
| `main.py` | **修改**：启动时调用 `get_graph().build_from_disk()` |
| `task/graph.py` | **不变**：保留 `_initial_status`、`_would_create_cycle` 等纯逻辑函数 |
| `task/store.py` | **不变**：`load_task`、`save_task` 仍由 graph_index 内部调用 |

### 13.6 性能对比

| 操作 | 改造前 | 改造后 |
|------|--------|--------|
| `list_tasks()` | O(N) 磁盘 glob + load | O(1) 内存列表 |
| `complete_task()` | O(N) 磁盘 glob（全扫找下游） | O(D) 内存反向索引查询 |
| `get_task()` | O(1) 单文件 load | O(1) 内存查询 |
| `create_task()` | O(1) 单文件 write | O(1) 内存 + write + 重建索引 |
| `delete_task()` | O(N) 磁盘 glob（全扫清引用） | O(D) 内存反向索引 |
| `all_completed()` | O(N) 磁盘 glob | O(1) 内存遍历 |

### 13.7 兜底机制

每个 API 函数开头调用 `_ensure_graph()`：

```python
def _ensure_graph():
    g = get_graph()
    if not g.initialized:
        g.build_from_disk()   # 兜底：内存未初始化时从磁盘加载
    return g
```

即使启动时未显式调用 `build_from_disk()`（如测试环境），API 也能正常工作。

### 13.8 并发安全

- **内存锁**：`threading.RLock` 保护 `_tasks` 和 `_blocks` 的读写
- **磁盘锁**：`claim_task` 保留 `.lock` 文件排他创建机制（多进程安全）
- **写入顺序**：先更新内存，再写磁盘（内存优先，磁盘兜底）



