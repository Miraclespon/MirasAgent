# Sub-Agent 系统设计

## 概述

新建 `subagents/` 包，实现基于字典配置 + `subagent` 工具分派 + `astream()` 异步并发的子智能体系统。主智能体自动判断任务归属，通过 `subagent` 工具将任务委派给对应子智能体，子智能体独立执行后返回结果。

参考：DeepAgents 子智能体机制（字典配置、task 工具、astream 并发、禁止嵌套）。

---

## 文件结构

```
subagents/
├── __init__.py      # 公开 API: init_subagents(), get_registry()
├── config.py        # 默认参数（max_turns=15 等）
├── spec.py          # SubAgentSpec 数据类
├── registry.py      # SubAgentRegistry
├── runner.py        # SubAgentRunner（异步执行）
└── tool.py          # SubagentTool（分派工具入口）

prompt/sections/subagents.py  # 注入可用助手列表到系统提示词
```

---

## 各模块设计

### 1. `spec.py` — SubAgentSpec

子智能体的定义数据结构，对齐 DeepAgents 字典配置的五个字段：

```python
@dataclass
class SubAgentSpec:
    name: str             # 唯一标识，LLM 调用 subagent 时通过 subagent_type 匹配
    description: str      # 职责描述，主智能体靠它判断该用哪个助手
    system_prompt: str    # 子智能体自己的系统提示词
    tools: list[str]      # 可用的工具名列表（字符串），执行时从 ToolManager 懒加载
    model: str | None     # 可选，不填则继承主智能体模型
```

约束：
- `name` 必须唯一，注册时检查重复
- `description` 是 LLM 选助手的唯一依据，必须写清楚调用场景
- `tools` 存字符串名而非实例，保持配置的轻量性

### 2. `registry.py` — SubAgentRegistry

```python
class SubAgentRegistry:
    def register(self, spec: SubAgentSpec) -> None:  # 注册，重名报错
    def get(self, name: str) -> SubAgentSpec:         # 按名查找
    def list_for_llm(self) -> list[dict]:              # 返回 {name, description} 列表
```

职责极窄：显式注册、按名查找、为 LLM 提供可用列表。不做自动发现、不扫描目录。

### 3. `runner.py` — SubAgentRunner

异步执行子智能体任务：

```python
class SubAgentRunner:
    async def run(self, spec: SubAgentSpec, task_description: str) -> str:
        """单个子智能体执行。接收纯文本任务描述，
        走 astream 循环直到 LLM 产出最终文本。"""

    async def run_concurrent(
        self, tasks: list[tuple[SubAgentSpec, str]]
    ) -> list[str]:
        """并发执行多个子智能体，用 asyncio.gather() 调度。"""
```

关键设计：
- 子智能体接收纯文本任务描述，不接收完整消息历史——保持上下文隔离
- 内部 astream 循环：调 LLM → 解析 tool_calls → 执行工具 → 结果塞回 → 继续，直到 stop_reason != "tool_use"
- 子智能体不能调用 `subagent` 工具——禁止递归分派（嵌套不可靠）
- 工具从 ToolManager 按名懒加载，走同一个 execute_tool()，权限钩子对子智能体同样生效
- max_turns 默认 15 轮，防死循环

### 4. `tool.py` — SubagentTool

LLM 可见的分派工具：

```python
class SubagentTool(BaseTool):
    name = "subagent"
    description = "将任务委派给指定的子智能体。可用的 subagent_type 列表见系统提示词。"
    risk_level = 2
    checkpointable = True  # L4 门禁要求

    async def execute(self, subagent_type: str, description: str) -> str:
        # 1. registry.get(subagent_type) 取出 spec
        # 2. runner.run(spec, description) 等待结果
        # 3. 返回子智能体最终文本
```

流程：`LLM 决定分派 → tool_call(subagent) → execute → runner.run() → 返回结果 → LLM 整合回复`

### 5. `prompt/sections/subagents.py`

注入可用子智能体列表到系统提示词：

```xml
<available_subagents>
- search_helper: 用于联网搜索公开资料，整理搜索结果
- code_helper: 用于编写和修改代码文件
</available_subagents>
```

优先级 30（在 tools=10 和 task=65 之间）。

### 6. `config.py`

```python
MAX_TURNS = 15  # 子智能体最大轮次
```

---

## 初始化流程

在 `main.py` 的 init 阶段：

```python
# 1. 创建 registry
registry = SubAgentRegistry()

# 2. 注册子智能体（代码配置）
registry.register(SubAgentSpec(
    name="search_helper",
    description="用于联网搜索公开资料...",
    system_prompt="你是一个搜索助手...",
    tools=["bash", "read_file", "grep", "glob"],
))

# 3. 创建 runner
runner = SubAgentRunner()

# 4. 传给 prompt section 和 tool
set_subagent_registry(registry)
```

---

## 与现有系统的关系

- 新建 `subagents/` 包，不修改现有的 `subagent.py` 和 `multi_agent.py`
- `SubagentTool` 注册到 `tools/__init__.py` 的 `__all__` 中，自动发现
- 子智能体工具集中不包含 `subagent` 自身——防止递归嵌套
