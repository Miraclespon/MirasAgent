# SubAgent Role 预设设计

**日期:** 2026-07-07
**状态:** 已评审

## 目标

当前每新增一个子智能体需手动填写 tools / system_prompt / max_risk 五个字段，重复且易出错。引入 `role` 预设机制，一个 role 绑定一套默认配置，创建子智能体时一行搞定，需要差异时覆盖单字段。

## 四种 Role

取自 KamaClaude 的 planner/executor/reviewer 三分类，拓展为四种（加 analyst 覆盖数据搜集场景）：

| Role | 工具 | max_risk | 职责 |
|------|------|----------|------|
| `analyst` | grep, glob, read_file | 1 | 只读分析，搜索信息，输出结构化摘要 |
| `planner` | grep, glob, read_file, task_create, task_update | 1 | 拆解任务，制定执行计划，分配子任务 |
| `executor` | bash, write_file, read_file, grep, glob | 2 | 执行编码任务，修改文件，运行命令 |
| `reviewer` | grep, glob, read_file | 1 | 审查代码质量，挑问题给建议，只审不改 |

每个 role 附带 system_prompt 模板（`{name}` 和 `{description}` 占位符自动填充）。

## 改动清单

| 文件 | 改动 |
|------|------|
| `subagents/roles.py`（新建）| 四种 Role 预设：名称、system_prompt 模板、工具列表、max_risk |
| `subagents/spec.py` | `SubAgentSpec` 加 `role` 可选字段，`__post_init__` 中若 role 非空则自动补齐缺失字段 |
| `tools/subagent.py` | `SubagentArgs` 加 `role` 参数；动态创建路径中如果传了 role 则从预设取默认值，显式传的字段覆盖预设 |
| `prompt/sections/tools.py` 或相应 section | `subagent` 工具描述中列出四种 role 及各自能力边界 |
| `main.py` | 现有的静态 SubAgentSpec 声明可改用 `role` 简化（可选，无 behavior 变化） |

## 降级逻辑

```
创建 SubAgentSpec 时：
  1. 如果传了 role → 从 roles.py 取预设
  2. 用户显式传的字段覆盖预设（如 role="analyst" + max_risk=2）
  3. 如果没传 role → 保持现有行为，全手动
```

动态创建时同样：
```
subagent(role="analyst", name="debugger", description="找bug")
  → tools=["grep","glob","read_file"], max_risk=1, system_prompt=自动生成

subagent(role="analyst", name="debugger", max_risk=2, description="找bug")
  → 同上但 max_risk 被显式覆盖为 2
```

## 系统提示词注入

prompt 中 subagent 工具描述应包含 role 列表：

```
<available_subagent_roles>
- analyst: 只读分析，工具 read-only，风险上限 1
- planner: 任务拆解，工具 read-only + task，风险上限 1
- executor: 读写执行，工具 full，风险上限 2
- reviewer: 代码审查，工具 read-only，风险上限 1
</available_subagent_roles>
```

## 无需改动的部分

- `subagents/runner.py` — 执行逻辑不关心 role，只消费 SubAgentSpec
- `subagents/dispatcher.py` — 异步派发不感知 role
- `subagents/registry.py` — 注册表不变
- `subagents/event_bus.py` / `subagents/events.py` — 事件系统不变
- `permission/roles.py` — 用户角色体系独立，不倒挂

## 与 permission/roles.py 的关系

两套独立。permission 的角色管"用户能做什么"（viewer/assistant/developer/admin），subagent 的角色管"这个子智能体被赋予什么能力"（analyst/planner/executor/reviewer）。互不引用。
