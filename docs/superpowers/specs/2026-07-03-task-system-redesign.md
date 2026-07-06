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

### 7.1 claim_task 门控

```
claim_task(t2):
  ├─ t2.status != pending → 拒绝 "Task t2 is currently blocked/in_progress"
  ├─ 存在未满足的依赖 → 拒绝 "Blocked by: [t1]"
  └─ 通过 → status = in_progress, owner = agent
```

### 7.2 finish 门控

```
Agent 尝试结束 (submit_result / stop_reason=end_turn):
  │
  ▼
扫描 .tasks/ 下所有 JSON，按当前 group_id 过滤
  │
  ├─ 存在非 completed 任务
  │      → 拒绝，返回未完成任务列表（含 status）
  │
  └─ 全部 completed
         → 逐个删除这些 JSON 文件
         → 放行
```

### 7.3 拆解提醒

Agent 收到复杂请求时（事件绑定较多、多文件操作），系统提醒：
> "如果此请求涉及多个步骤，请先用 create_task 拆解为 3-7 个子任务。"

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
