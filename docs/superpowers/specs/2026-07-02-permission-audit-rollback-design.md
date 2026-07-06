# 权限管控 + 审计 + 回滚 设计文档

## 概述

三个独立系统，通过已有的 hooks/tool 管线接入：

| 系统 | 用途 | 接入点 |
|------|------|--------|
| 权限管控 | 控制不同角色能执行哪些工具 | PRE_TOOL_USE 拦截器 |
| 文件检查点 | 变更前快照，支持回滚 | BaseTool.before_execute |
| 审计日志 | 记录发生过什么，可追溯 | ON_TOOL_END 观察者 |

---

## 1. 风险等级系统

### 1.0 permission

```
                              LLM 生成 tool_use
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────┐
│  第 0 层：Pydantic Schema 校验（框架自动）                              │
│  参数类型/必填不合法 → 直接拒绝，不进入后续流程                            │
└─────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────┐
│  第 1 层：validate_args() — 参数结构校验（BaseTool.before_execute）     │
│  参数是否合法？是否在范围内？                                            │
│  Bash:     command 非空、≤10000字符                                   │
│  Write/Edit/Read/Move:  path 非空 + safe_path 校验                    │
│  Subagent:   description 非空、≤5000字符                              │
│                                                                     │
│  失败 → ToolResult.fail("Invalid args: ... Please fix and retry.")   │
│        LLM 看到错误描述，修正参数重试                                    │
└─────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────┐
│  第 2 层：resolve_risk() — 风险计算（PRE_TOOL_USE hooks拦截器 ）        │
│  工具不只看名字，更要看参数。                                          │
│                                                                     │
│  输入: tool_name + base_level + args                                 │
│         │              │           │                                  │
│  遍历 7 条规则:       每个工具        LLM 传入的参数                    │
│    升级规则 (4条):                                                   │
│    作用域逃逸    →     所有工具     路径出工作区 → floor(L3)          │
│    危险命令      →     bash        rm, sudo, chmod, ... → +1        │
│    代码执行      →     bash        python, node, bash, ... → +1     │
│    外部交互      →     bash        curl, wget, pip, ... → +1        │
│    容器/系统     →     bash        docker, kubectl, ... → +1        │
│                                                                     │
│    降级规则 (2条):                                                   │
│    纯观测命令    →     bash        ls, cat, git status → -1          │
│    只读子代理    →     subagent    白名单全L1 → -1                    │
│                                                                     │
│  输出: final_risk (1-4)                                             │
└─────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
┌─────────────────────────────────────────────────────────────────────┐
│  第 3 层：角色决策（PRE_TOOL_USE 拦截器）                             │
│                                                                     │
│  final_risk                  vs       当前角色的两个参数              │
│  ──────────                           ──────────────                 │
│  由 resolve_risk 输出                  max_risk / auto_approve        │
│                                                                     │
│        viewer (1,1)   assistant (2,2)  developer (3,2)  admin (4,3)│
│  L1     ✓静默          ✓静默           ✓静默           ✓静默         │
│  L2     ✗拒绝          ✓静默           ✓静默           ✓静默         │
│  L3     ✗拒绝          ✗拒绝           ⚠确认          ✓静默         │
│  L4     ✗拒绝          ✗拒绝           ✗拒绝          ⚠确认         │
│                                                                     │
│  ✓ = ≤ auto_approve → 放行                                          │
│  ⚠ = > auto_approve, ≤ max_risk → 用户确认                           │
│  ✗ = > max_risk → 拒绝                                              │
└─────────────────────────────────────────────────────────────────────┘
                                    │
                                    ▼
                              执行或拒绝
```

### 1.1 四级定义

| 等级 | 定义 | 工具分布 | 控制策略 |
|------|------|---------|---------|
| L1 | 纯读取，无副作用 | read_file, glob, grep, list_tasks, get_task, list_teammates | 放行 |
| L2 | 修改本地状态，可逆 | write_file, edit_file, todo_write, create_task, claim_task, complete_task, load_skill, compact, send_message, release_request, review_plan | 风险计算 + 参数校验 + 部分tool调用采用变更前快照 + 审计记录 |
| L3 | 有自主执行能力 | bash, subagent, spawn_teammate, request_shutdown, submit_plan, submit_result | L2 全部 + 人工确认 + 审计记录 |
| L4 | 严重破坏 | 无工具默认 L4，通过参数升级到达 | 无回滚方案则禁止执行 |

### 1.2 BaseTool 声明

```python
class BaseTool(ABC):
    risk_level: int = 4  # 默认最高风险，新增工具必须主动降低
```

### 1.3 统一升降级规则引擎

所有工具共用一套规则库。每条规则声明：适用工具、匹配条件、升降量（+1/-1）、原因。

```python
RiskRule = namedtuple("RiskRule", ["tools", "condition", "delta", "reason"])
```

> 风险计算不是单纯按照 delta 进行风险计算，例如，超出项目范围的文件操作，直接`amx`
>
> `(risk_level,3)` 。

**升级规则（5 条）：**

| # | tools | condition | delta |
|---|---------|------|------|
| 1 | `["*"]` | 文件路径或命令参数逃逸工作区 | +1 |
| 2 | `["bash"]` | 匹配危险关键字（rm, sudo, mkfs, dd, chmod, `> /dev` 等） | +1 |
| 3 | `["bash"]` | 启动了解释器/编译器（python, node, bash, sh 等） | +1 |
| 4 | `["bash"]` | 下载器/包管理器（curl, wget, pip, npm install 等） | +1 |
| 5 | `["bash"]` | 容器/系统控制（docker, kubectl, systemctl, service） | +1 |

**降级规则（2 条）：**

| # | tools | condition | delta |
|---|---------|------|------|
| 1 | `["bash"]` | 纯观测命令（ls, cat, pwd, git status, find 无 -exec 等） | -1 |
| 2 | `["subagent", "spawn_teammate"]` | 工具白名单全为 L1（只读子代理） | -1 |

**核心函数：**

```python
def resolve_risk(tool_name: str, base_level: int, args: dict) -> int:
    level = base_level
    for rule in RISK_RULES:
        if tool_name in rule.tools or "*" in rule.tools:
            if rule.condition(tool_name, args):
                level += rule.delta
    return max(1, min(4, level))
```

核心思想：**风险不只看"调用了什么工具"，更要看"拿什么参数来调"。**

```
LLM 输出: bash(command="ls /tmp")
              │
              ▼
Step 1: 查工具基础等级 → bash 的基础等级 = L2（中）
              │
              ▼
Step 2: 参数升级检查 → "ls /tmp" 不匹配任何危险规则 → 保持 L2
              │
              ▼
Step 3: 最终等级 = L2 → 不弹确认框，记录变更前状态，执行
```

同一个工具，换个参数，流程就变了：

```
LLM 输出: bash(command="rm -rf ./build/")
              │
              ▼
Step 1: 查工具基础等级 → bash 的基础等级 = L2（中）
              │
              ▼
Step 2: 参数升级检查 → "rm -rf" 匹配危险命令规则 → 升级到 L3（高）
              │
              ▼
Step 3: 最终等级 = L3 → 弹确认框 + 完整审计 + 变更前快照
```

### 1.4 执行时机

在 `BaseTool.before_execute()` 中运行，execute 之前。每次工具调用都走一遍。

执行流程展示：

```
LLM 输出 bash("python train.py")
                  │
                  ▼
        base_level = 3（来自 BashTool）
                  │
                  ▼
        resolve_risk("bash", 3, {"command": "python train.py"})
                  │
                  ▼
        遍历规则：
          规则1: 作用域逃逸？ → 不匹配 → 不变
          规则2: 危险命令？ → 不匹配 → 不变  
          规则3: 代码执行？ → 匹配 "python" → level = 3+1 = 4
          规则4: 外部交互？ → 不匹配 → 不变
          规则5: 纯观测？ → 不匹配（有 python）→ 不变
                  │
                  ▼
        最终 = 4 → 直接拒绝
```

---

## 2. 角色系统

### 2.1 角色 = 两个参数

- `max_risk`：允许执行的最高风险等级，超出直接拒绝
- `auto_approve`：此等级以下静默放行，超过需用户确认

### 2.2 四个角色

| 角色 | max_risk | auto_approve | 效果 |
|------|----------|-------------|------|
| viewer | 1 | 1 | 纯读，静默放行 |
| assistant | 2 | 2 | 能改文件，不能跑 bash，静默放行 |
| developer（默认） | 3 | 2 | 能跑 bash，L3 时弹框确认 |
| admin | 4 | 3 | 近乎全部放行，仅严重危险弹框 |

### 2.3 决策逻辑

```
最终等级 ≤ auto_approve     → 静默放行
auto < 最终等级 ≤ max       → 弹框确认
最终等级 > max              → 直接拒绝
```

### 2.4 角色切换

- 用户手动 `/role <name>` 切换
- 默认角色：developer
- 角色存为会话级变量，每次工具调用时读取
- 不做自动推断

---

## 3. 权限接入点：PRE_TOOL_USE 拦截器

扩展现有的 `hooks/interceptors/permission_bridge.py`，接入完整管线：

```
收到 tool_use
        │
        ▼
resolve_risk(tool_name, base_level, args) → 最终等级
        │
        ▼
与当前角色对比
        │
        ├─ ≤ auto_approve → 返回 None（放行）
        ├─ ≤ max_risk     → 弹出确认框 → 返回决策
        └─ > max_risk     → 返回拒绝原因（阻断）
```

拦截器返回 `None`（放行）或字符串原因（阻断），现有钩子系统处理后续逻辑。

---

## 4. 文件检查点（回滚）

> 针对 L4 级别的，只有当当前的BaseTool的checkpointable为`True`时，才找用户确认，否则直接拒绝执行。

### 4.1 范围

仅覆盖 `checkpointable = True` 的工具。例如：write_file、edit_file。

执行时期：BaseTool.before_execute()

### 4.2 BaseTool 声明

```python
class BaseTool(ABC):
    checkpointable: bool = False
```

### 4.3 工作机制

**save_checkpoint(path)** — 操作文件前调用

```
读取磁盘上 path 的当前内容
  → 文件存在 → 内容写入 .checkpoints/{key}/{序号}
   - key：文件路径名（E_project_agent_miracle_config.py），用于表示是哪个文件的快照
   - seq：原子锁 递增的一个值，每次 +1。同一文件改 3 次就有 1、2、3 三个序号。
  → 文件不存在 → 写入 __NEW_FILE__ 标记
  → 序号由 .seq 文件 + 锁原子递增
```

**rollback_file(path)** — 撤销最近一次修改

```
取最大序号文件 → 读出旧内容 → 写回磁盘 → 删快照文件
  → 内容 == __NEW_FILE__ → 说明原本没这文件 → 删文件
  → 快照目录空了（只剩 .path 和 .seq） → 全删，目录清除
```

同一文件被改 3 次，快照目录里就有 1、2、3 三个文件。每次 rollback pop 最大序号，逐步回退：

```
C://project/main.py被操作了三次，并保存了三次快照
当前磁盘: v3    快照目录: [1:v1, 2:v2, 3:v3]
.checkpoint
	|---C_project_main.py
			|--1
			|--2
			|--3

rollback → 取 3 → 写回 v2 → 删 3    快照目录: [1:v1, 2:v2]
rollback → 取 2 → 写回 v1 → 删 2    快照目录: [1:v1]
rollback → 取 1 → 写回 v1 → 删 1    快照目录空了 → 整个目录清除
```

### 4.4 存储

- **内存 dict**：`{file_path: [内容栈]}`，会话级访问速度
- 每文件每轮一个条目——同一文件被改 3 次就有 3 层栈
- 仅会话期间有效，进程退出即清空

### 4.5 Rollback 工具

```python
rollback(file: str)       → 撤销该文件最后一次修改
rollback(all: bool=True)  → 恢复所有文件到会话开始前状态
```

### 4.6 清理快照

```
Agent 启动时调用一次 异步调用 cleanup_checkpoints()
全局标志 _CLEANED 保证一个会话周期内只执行一次
遍历 .checkpoints/ 下每个子目录
找出目录中最新的快照文件（只看纯数字文件名）
如果最新快照的 mtime 都超过 7 天 → 整目录删掉
文件系统 mtime 是最后修改时间，自动由操作系统维护
```

### 4.7 扩展性

未来新增工具只需设 `checkpointable = True`，`save_checkpoint()` 是工具无关的——接收 (file_path, content) 入栈即可。

---

## 5. 审计日志

### 5.1 记录范围

所有工具执行，无论风险等级、是否可回滚。

### 5.2 格式

JSONL，每行一条：

```json
{"time": "2026-07-02T14:32:05", "tool": "write_file", "params": "path=a.py", "status": "ok"}
{"time": "2026-07-02T14:32:08", "tool": "bash", "params": "command=ls", "status": "ok"}
{"time": "2026-07-02T14:32:12", "tool": "write_file", "params": "path=b.py", "status": "error: path escape"}
```

### 5.3 保留策略

- 保留 7 天
- 清理方式：Agent 启动时启动守护线程，扫描审计目录删除过期日志，完成后线程退出
- 每个会话生命周期内只删一次

### 5.4 查阅方式

| 接口 | 使用者 | 方式 |
|------|--------|------|
| `/audit` | 用户 | CLI 命令，打印最近 N 条审计日志 |
| `show_audit` | LLM | 工具，返回最近 N 条结构化文本日志 |

### 5.5 存储位置

`<project>/.audit/audit-<session-id>.jsonl`

---

## 6. 完整执行流程

```
agent_loop 启动
  │
  ├─ [仅一次] 守护线程：清理过期审计日志（>7天）
  │
  ├─ LLM 返回 tool_use 列表
  │
  ├─ 对每个 tool_use：
  │     │
  │     ├─ PRE_TOOL_USE 拦截器：
  │     │     resolve_risk() → 与角色对比 → 放行/确认/拒绝
  │     │
  │     ├─ before_execute:
  │     │     如果 checkpointable → save_checkpoint(file_path, old_content)
  │     │
  │     ├─ execute(...)
  │     │
  │     └─ ON_TOOL_END 观察者：
  │           追加一条审计日志（JSONL）
  │
  └─ 会话结束：内存中检查点自动释放
```

---

## 7. 文件变更清单

| 文件 | 变更 |
|------|------|
| `tools/base.py` | 新增 `risk_level: int = 4` 和 `checkpointable: bool = False` |
| `permission/__init__.py` | 新模块入口 |
| `permission/rules.py` | 升降级规则库 + `resolve_risk()` |
| `permission/roles.py` | 角色定义、角色存储、`/role` 命令 |
| `checkpoint/__init__.py` | 新模块入口 |
| `checkpoint/manager.py` | `save_checkpoint()`、`rollback()`、内存栈管理 |
| `audit/__init__.py` | 新模块入口 |
| `audit/logger.py` | JSONL 写入、清理守护线程、`/history` 命令、`show_history` 工具 |
| `hooks/interceptors/permission_bridge.py` | 扩展：接入完整风险+角色管线（当前仅基础拒绝列表） |
| `hooks/observers/tool_logger.py` | 扩展：每次执行写入审计 JSONL |
| `main.py` | 启动时审计清理、注册审计/检查点工具 |

---

## 8. 不做的事

- 不做跨会话回滚（仅限会话范围）
- 不跟踪 bash 的文件变更（明确排除）
- 不做角色自动推断
- 不做文件间的回滚依赖推断
- 不做永久版本历史（git 已经管了这个）



# Extra

## 中断恢复

> 我目前的CLI项目的人工审批是人工即时审批，而很多Agent项目，例如Web服务，人工审批可能发生在几小时后，不保存就等于失忆，必须保存相关执行状态（消息历史、当前图节点位置、`__interrupt__` 信息）。实际过程使用redis/数据库来保存





