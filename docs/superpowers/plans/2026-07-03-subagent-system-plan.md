# Sub-Agent System Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 新建 `subagents/` 包，实现字典配置 + `subagent` 工具分派 + `astream()` 异步并发的子智能体系统。

**Architecture:** 六个模块：`spec.py`（数据类）、`registry.py`（注册表）、`runner.py`（异步执行器）、`config.py`（默认参数）、`tool.py` 不单独存在——保留现有 `tools/subagent.py` 位置但替换为实现，`prompt/sections/subagents.py`（注入可用列表）。工具入口同步（匹配 BaseTool），内部 runner 通过 `asyncio.to_thread()` 实现异步 LLM 调用。

**Tech Stack:** Python, asyncio, Anthropic SDK (sync client, wrapped via asyncio.to_thread), Pydantic

---

## 文件清单

| 操作 | 文件 | 职责 |
|------|------|------|
| 创建 | `subagents/__init__.py` | 公开 API：init/registry/runner 全局单例 |
| 创建 | `subagents/config.py` | max_turns=15 |
| 创建 | `subagents/spec.py` | SubAgentSpec 数据类 |
| 创建 | `subagents/registry.py` | SubAgentRegistry 注册/查找/列出 |
| 创建 | `subagents/runner.py` | SubAgentRunner 异步执行器 |
| 修改 | `tools/subagent.py` | 替换为新的 SubagentTool（内部调用 subagents runner） |
| 创建 | `prompt/sections/subagents.py` | 注入可用子智能体列表 |
| 修改 | `prompt/prompt.py` | 注册 subagents section |
| 修改 | `main.py` | 初始化 init_subagents() |

---

### Task 1: Create `subagents/config.py`

**Files:**
- Create: `subagents/config.py`

- [ ] **Step 1: Write the file**

```python
"""Sub-agent system configuration."""

# 子智能体最大执行轮次（防死循环）
MAX_TURNS = 15
```

- [ ] **Step 2: Commit**

```bash
git add subagents/config.py
git commit -m "feat: add subagents/config.py with MAX_TURNS default"
```

---

### Task 2: Create `subagents/spec.py`

**Files:**
- Create: `subagents/spec.py`

- [ ] **Step 1: Write the file**

```python
"""SubAgentSpec — 子智能体的身份定义数据结构。"""

from dataclasses import dataclass, field


@dataclass
class SubAgentSpec:
    """子智能体定义，对齐 DeepAgents 字典配置的五个字段。

    name + description 是 LLM 判断"该用哪个助手"的唯一依据，
    description 必须写清楚职责和调用场景。
    """

    name: str                          # 唯一标识，LLM 通过 subagent_type 匹配
    description: str                   # 职责描述，主智能体据此判断是否调用
    system_prompt: str                 # 子智能体自己的系统提示词
    tools: list[str] = field(default_factory=list)  # 可用工具名列表（字符串）
    model: str | None = None           # None = 继承主智能体模型
```

- [ ] **Step 2: Commit**

```bash
git add subagents/spec.py
git commit -m "feat: add SubAgentSpec dataclass"
```

---

### Task 3: Create `subagents/registry.py`

**Files:**
- Create: `subagents/registry.py`

- [ ] **Step 1: Write the file**

```python
"""SubAgentRegistry — 子智能体注册表，启动时注册，运行时查询。"""

from subagents.spec import SubAgentSpec


class SubAgentRegistry:
    """子智能体注册表。职责极窄：注册、查找、为 LLM 列清单。"""

    def __init__(self):
        self._specs: dict[str, SubAgentSpec] = {}

    def register(self, spec: SubAgentSpec) -> None:
        """注册一个子智能体，name 重复时报错。"""
        if spec.name in self._specs:
            raise ValueError(
                f"Sub-agent name '{spec.name}' already registered. "
                f"Existing: {list(self._specs.keys())}"
            )
        self._specs[spec.name] = spec

    def get(self, name: str) -> SubAgentSpec:
        """按 name 查找子智能体。找不到抛 KeyError。"""
        if name not in self._specs:
            raise KeyError(
                f"Sub-agent '{name}' not found. "
                f"Available: {list(self._specs.keys())}"
            )
        return self._specs[name]

    def list_for_llm(self) -> list[dict]:
        """返回所有子智能体的 {name, description} 列表，
        供 prompt section 注入系统提示词，让 LLM 知道有哪些助手可用。"""
        return [
            {"name": s.name, "description": s.description}
            for s in self._specs.values()
        ]

    def __len__(self) -> int:
        return len(self._specs)
```

- [ ] **Step 2: Commit**

```bash
git add subagents/registry.py
git commit -m "feat: add SubAgentRegistry"
```

---

### Task 4: Create `subagents/runner.py`

**Files:**
- Create: `subagents/runner.py`

- [ ] **Step 1: Write the file**

```python
"""SubAgentRunner — 异步执行子智能体任务。"""

from __future__ import annotations

import asyncio

from config import client, MODEL
from subagents.config import MAX_TURNS
from subagents.spec import SubAgentSpec


class SubAgentRunner:
    """异步执行子智能体任务。

    单个子智能体：拿到 spec → 用自己的 system_prompt + 工具
    → astream 循环 → 直到 stop_reason != 'tool_use' → 返回最终文本。

    LLM 调用通过 asyncio.to_thread() 包装同步 client，
    工具执行同步进行（匹配 BaseTool 接口）。
    """

    def __init__(self, max_turns: int = MAX_TURNS):
        self.max_turns = max_turns

    async def run(self, spec: SubAgentSpec, task_description: str) -> str:
        """执行单个子智能体，返回最终文本结果。"""
        from tools import ToolManager

        mgr = ToolManager()
        tool_names = list(spec.tools)

        # 构建工具 schema 和 handler 映射
        tool_schemas = [
            mgr.get_tool_schema(name)
            for name in tool_names
            if name in mgr.tool_classes
        ]
        handlers = {
            name: mgr.create_tool(name)
            for name in tool_names
            if mgr.create_tool(name)
        }

        # 禁止递归：子智能体不能调用 subagent 工具
        handlers.pop("subagent", None)
        tool_schemas = [t for t in tool_schemas if t.get("name") != "subagent"]

        messages: list[dict] = [{"role": "user", "content": task_description}]

        # ── astream 循环 ──
        for _ in range(self.max_turns):
            response = await asyncio.to_thread(
                client.messages.create,
                model=spec.model or MODEL,
                system=spec.system_prompt,
                messages=messages,
                tools=tool_schemas,
                max_tokens=8000,
            )
            messages.append({"role": "assistant", "content": response.content})

            if response.stop_reason != "tool_use":
                break

            # 执行工具调用
            results = []
            for block in response.content:
                if block.type != "tool_use":
                    continue
                handler = handlers.get(block.name)
                if handler:
                    result = handler.execute(**block.input)
                    output = str(result.result)
                else:
                    output = f"Unknown tool: {block.name}"
                results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": output,
                })
            messages.append({"role": "user", "content": results})

        # ── 提取最终文本 ──
        for msg in reversed(messages):
            if msg["role"] == "assistant":
                text = self._extract_text(msg["content"])
                if text:
                    return text
        return "Subagent stopped without final answer."

    async def run_concurrent(
        self, tasks: list[tuple[SubAgentSpec, str]],
    ) -> list[str]:
        """并发执行多个子智能体，用 asyncio.gather() 调度。"""
        return await asyncio.gather(
            *[self.run(spec, desc) for spec, desc in tasks]
        )

    @staticmethod
    def _extract_text(content) -> str:
        if isinstance(content, list):
            return "\n".join(
                b.text for b in content
                if getattr(b, "type", None) == "text"
            )
        return str(content)
```

- [ ] **Step 2: Commit**

```bash
git add subagents/runner.py
git commit -m "feat: add SubAgentRunner with async execution"
```

---

### Task 5: Create `subagents/__init__.py`

**Files:**
- Create: `subagents/__init__.py`

- [ ] **Step 1: Write the file**

```python
"""Sub-agents package — 字典配置 + subagent 工具分派 + 异步并发执行。

Usage:
    from subagents import init_subagents, SubAgentSpec, get_registry, get_runner

    specs = [
        SubAgentSpec(
            name="search_helper",
            description="用于联网搜索公开资料，整理搜索结果",
            system_prompt="你是一个搜索助手...",
            tools=["bash", "grep", "glob", "read_file"],
        ),
    ]
    init_subagents(specs)
"""

from subagents.spec import SubAgentSpec
from subagents.registry import SubAgentRegistry
from subagents.runner import SubAgentRunner

_registry: SubAgentRegistry | None = None
_runner: SubAgentRunner | None = None


def init_subagents(specs: list[SubAgentSpec]) -> None:
    """初始化子智能体系统。启动时调用一次。

    创建 registry 并注册所有 specs，创建 runner 实例。
    """
    global _registry, _runner
    _registry = SubAgentRegistry()
    for spec in specs:
        _registry.register(spec)
    _runner = SubAgentRunner()


def get_registry() -> SubAgentRegistry | None:
    """获取全局注册表。init_subagents() 前返回 None。"""
    return _registry


def get_runner() -> SubAgentRunner | None:
    """获取全局执行器。init_subagents() 前返回 None。"""
    return _runner
```

- [ ] **Step 2: Commit**

```bash
git add subagents/__init__.py
git commit -m "feat: add subagents/__init__.py with init/get_registry/get_runner"
```

---

### Task 6: Replace `tools/subagent.py` with new async-backed version

**Files:**
- Modify: `tools/subagent.py`

- [ ] **Step 1: Read the current file to confirm content**

Run: `cat tools/subagent.py`
(Should match the existing SubagentTool that calls run_subagent synchronously)

- [ ] **Step 2: Replace the file**

```python
"""Subagent tool — 主智能体通过此工具将任务委派给子智能体。"""

import asyncio

from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult


class SubagentArgs(BaseModel):
    subagent_type: str = Field(
        description="要调用的子智能体名称，必须从 <available_subagents> 列表中选择"
    )
    description: str = Field(
        description="交给子智能体的具体任务描述。要明确、具体，子智能体据此独立完成。"
    )


class SubagentTool(BaseTool):
    """主智能体通过此工具将任务委派给子智能体。

    LLM 调用形式：
      subagent(subagent_type="search_helper", description="搜索 Python 异步编程资料")

    流程：
      1. 从 registry 取出 SubAgentSpec
      2. 调用 runner.run(spec, description) 异步执行
      3. 返回子智能体的最终文本结果
    """

    name = "subagent"
    description = (
        "将复杂任务委派给专门的子智能体执行。"
        "可用的 subagent_type 列表见系统提示词中的 <available_subagents>。"
        "子智能体会独立完成子任务，返回最终结论。"
    )
    args_schema = SubagentArgs
    risk_level: int = 2
    checkpointable: bool = True

    def validate_args(self, **kwargs) -> str | None:
        subagent_type = kwargs.get("subagent_type", "").strip()
        desc = kwargs.get("description", "").strip()
        if not subagent_type:
            return "subagent_type is required"
        if not desc:
            return "description is required and must not be empty"
        if len(desc) > 5000:
            return f"description too long ({len(desc)} chars, max 5000)"
        return None

    def execute(self, subagent_type: str, description: str) -> ToolResult:
        from subagents import get_registry, get_runner

        registry = get_registry()
        runner = get_runner()

        if registry is None or runner is None:
            return ToolResult.fail(
                "Sub-agent system not initialized. Call init_subagents() first."
            )

        try:
            spec = registry.get(subagent_type)
        except KeyError as e:
            return ToolResult.fail(str(e))

        try:
            output = asyncio.run(runner.run(spec, description))
            return ToolResult.success(output)
        except Exception as e:
            return ToolResult.fail(f"Subagent error: {e}")
```

- [ ] **Step 3: Commit**

```bash
git add tools/subagent.py
git commit -m "feat: replace SubagentTool with async runner-backed implementation"
```

---

### Task 7: Create `prompt/sections/subagents.py`

**Files:**
- Create: `prompt/sections/subagents.py`

- [ ] **Step 1: Write the file**

```python
"""Sub-agents section — 注入可用子智能体列表到系统提示词。"""


def build(builder, query=None, **_kw) -> str:
    try:
        from subagents import get_registry
    except ImportError:
        return ""

    registry = get_registry()
    if registry is None:
        return ""

    specs = registry.list_for_llm()
    if not specs:
        return ""

    from utils.utils import create_xml

    lines = [f"{s['name']}: {s['description']}" for s in specs]
    return create_xml("available_subagents", lines=lines)
```

- [ ] **Step 2: Commit**

```bash
git add prompt/sections/subagents.py
git commit -m "feat: add subagents prompt section"
```

---

### Task 8: Modify `prompt/prompt.py` to register subagents section

**Files:**
- Modify: `prompt/prompt.py`

- [ ] **Step 1: Add import of subagents section module**

In `_init_builder()`, add `subagents` to the existing import from `prompt.sections`:

```python
# Before (line 17-19):
    from prompt.sections import (
        identity, tools, workspace, skills, memory,
        knowledge, multi_agent, task, runtime, recovery,
    )

# After:
    from prompt.sections import (
        identity, tools, workspace, skills, memory,
        knowledge, multi_agent, task, runtime, recovery,
        subagents,
    )
```

- [ ] **Step 2: Register the subagents section**

Add this line after the recovery registration (line 26), before skills (line 27):

```python
    b.register("recovery",    recovery.build,    priority=25)
    b.register("subagents",   subagents.build,   priority=28)   # <-- new
    b.register("skills",      skills.build,      priority=30)
```

(Section 注册代码在 lines 24-33 of `_init_builder()`)

- [ ] **Step 3: Commit**

```bash
git add prompt/prompt.py
git commit -m "feat: register subagents prompt section at priority 28"
```

---

### Task 9: Modify `main.py` to initialize subagents

**Files:**
- Modify: `main.py`

- [ ] **Step 1: Add subagents init call in the startup block**

In `agent_loop()`, inside the `if not _memory_init_done:` block, after the existing init calls (line 86 checkpoint cleanup), add:

```python
        _log("正在初始化子智能体系统...")
        from subagents import init_subagents, SubAgentSpec
        # ── 子智能体定义（代码配置） ──
        # 这里是占位示例，后续按需添加真正的子智能体定义
        init_subagents([])
```

The block should look like:

```python
        _log("正在清理过期检查点...")
        from checkpoint.manager import cleanup_checkpoints
        cleanup_checkpoints()

        _log("正在初始化子智能体系统...")
        from subagents import init_subagents, SubAgentSpec
        init_subagents([])

        _log("启动完成")
        _memory_init_done = True
```

- [ ] **Step 2: Verify the file is syntactically correct**

```bash
python -c "import ast; ast.parse(open('main.py').read()); print('OK')"
```

- [ ] **Step 3: Commit**

```bash
git add main.py
git commit -m "feat: initialize subagents system in agent_loop startup"
```

---

### Task 10: Integration verification

**Files:**
- None (verification only)

- [ ] **Step 1: Verify all imports resolve**

```bash
python -c "
from subagents import SubAgentSpec, SubAgentRegistry, SubAgentRunner, init_subagents, get_registry, get_runner

# Test: init with a dummy spec
spec = SubAgentSpec(
    name='test_helper',
    description='A test sub-agent for verification',
    system_prompt='You are a test helper. Reply with exactly: TEST_OK',
    tools=[],
)
init_subagents([spec])

# Test: registry
reg = get_registry()
assert reg is not None
assert len(reg) == 1
assert reg.get('test_helper').name == 'test_helper'

# Test: list_for_llm
llm_list = reg.list_for_llm()
assert len(llm_list) == 1
assert llm_list[0]['name'] == 'test_helper'

# Test: duplicate registration raises
try:
    reg.register(spec)
    assert False, 'Should have raised'
except ValueError:
    pass

# Test: unknown lookup raises
try:
    reg.get('nonexistent')
    assert False, 'Should have raised'
except KeyError:
    pass

# Test: runner exists
runner = get_runner()
assert runner is not None
assert runner.max_turns == 15

print('All integration checks passed')
"
```

- [ ] **Step 2: Verify prompt section builds without error**

```bash
python -c "
from prompt.prompt import _init_builder
b = _init_builder()
result = b.build()
assert '<available_subagents>' in result, f'Expected <available_subagents> in prompt, got:\n{result[-500:]}'
print('Prompt section OK')
"
```

- [ ] **Step 3: Verify tool schema is correct**

```bash
python -c "
from tools import TOOLS
subagent_tools = [t for t in TOOLS if t['name'] == 'subagent']
assert len(subagent_tools) == 1, f'Expected 1 subagent tool, got {len(subagent_tools)}'
schema = subagent_tools[0]
assert 'subagent_type' in str(schema['input_schema']), f'subagent_type not in schema: {schema}'
assert 'description' in str(schema['input_schema']), f'description not in schema: {schema}'
print('Tool schema OK')
"
```

- [ ] **Step 4: Commit (if any fixes were needed)**

(No commit needed if all verifications pass)
```

