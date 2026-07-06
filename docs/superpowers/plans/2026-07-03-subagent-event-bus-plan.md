# Sub-Agent Event Bus Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 实现事件总线暂停-恢复协议：子智能体遇到权限问题暂停 → 上报主智能体 → 用户裁决 → 恢复执行。

**Architecture:** PauseExecution 异常 + EventBus 全局单例 + SubAgentState 保存执行上下文 + ResolveEventTool 裁决工具。无文件 IO、无收件箱、纯内存通信。

**Tech Stack:** Python dataclasses, asyncio, existing BaseTool/ToolResult

---

## 文件清单

| 操作 | 文件 | 职责 |
|------|------|------|
| 修改 | `subagents/spec.py` | 新增 `max_risk` 字段 |
| 创建 | `subagents/events.py` | PauseExecution 异常 + SubAgentState |
| 创建 | `subagents/event_bus.py` | EventBus 全局单例 |
| 修改 | `subagents/runner.py` | 权限检查 + resume() 方法 |
| 修改 | `tools/subagent.py` | 捕获 PauseExecution，返回暂停 XML |
| 创建 | `tools/resolve_event.py` | ResolveEventTool |
| 修改 | `tools/__init__.py` | 注册 ResolveEventTool |

---

### Task 1: Add `max_risk` to SubAgentSpec

**Files:**
- Modify: `subagents/spec.py`

- [ ] **Step 1: Add the field**

```python
# After line 18 (model field), add:
    max_risk: int = 2                  # 子智能体 auto_approve 上限，超限触发事件上报
```

The full file becomes:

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
    max_risk: int = 2                  # 子智能体 auto_approve 上限，超限触发事件上报
```

- [ ] **Step 2: Verify syntax**

```bash
python -c "import ast; ast.parse(open('subagents/spec.py').read()); print('OK')"
```

- [ ] **Step 3: Commit**

```bash
git add subagents/spec.py
git commit -m "feat: add max_risk field to SubAgentSpec"
```

---

### Task 2: Create `subagents/events.py`

**Files:**
- Create: `subagents/events.py`

- [ ] **Step 1: Write the file**

```python
"""事件系统类型 — PauseExecution 异常 + SubAgentState 暂停上下文。"""

from dataclasses import dataclass, field


class PauseExecution(Exception):
    """子智能体暂停信号。runner 内部抛出，SubagentTool 捕获。

    携带 event_id + 暂停时的完整执行上下文，
    SubagentTool 将状态存入 EventBus，主智能体裁决后恢复。
    """

    def __init__(self, event_id: str, event_type: str,
                 payload: dict, state: SubAgentState):
        super().__init__(f"[{event_type}] {event_id}")
        self.event_id = event_id
        self.event_type = event_type
        self.payload = payload
        self.state = state


@dataclass
class SubAgentState:
    """暂停时的完整执行上下文，用于恢复。

    保存当前消息历史、待裁决的工具调用信息、已消耗轮次，
    resume() 据此从暂停点继续。
    """

    messages: list[dict]             # 暂停时的消息历史（含最后一条 assistant 消息）
    spec_name: str                   # SubAgentSpec.name，恢复时重新 lookup
    pending_block_id: str            # tool_use 块 ID
    pending_block_tool: str          # 工具名
    pending_block_args: dict         # 工具参数
    turns_used: int = 0              # 已消耗轮次
```

- [ ] **Step 2: Verify syntax**

```bash
python -c "import ast; ast.parse(open('subagents/events.py').read()); print('OK')"
```

- [ ] **Step 3: Commit**

```bash
git add subagents/events.py
git commit -m "feat: add PauseExecution exception and SubAgentState"
```

---

### Task 3: Create `subagents/event_bus.py`

**Files:**
- Create: `subagents/event_bus.py`

- [ ] **Step 1: Write the file**

```python
"""EventBus — 子智能体事件总线。停-存-等-恢复，纯内存、零 IO。"""

import uuid

from subagents.events import PauseExecution, SubAgentState


class EventBus:
    """子智能体事件总线。

    不是异步消息队列，而是结构化的暂停-恢复协议：
    - emit(): 存状态 + 抛 PauseExecution
    - resolve(): 取出状态，归还给调用者恢复执行
    """

    def __init__(self):
        self._pending: dict[str, SubAgentState] = {}

    def emit(self, event_type: str, payload: dict,
             state: SubAgentState) -> PauseExecution:
        """触发事件 → 存状态到内存 → 返回 PauseExecution 异常供调用者抛出。"""
        event_id = f"evt_{uuid.uuid4().hex[:8]}"
        state.event_id = event_id  # 方便调试
        self._pending[event_id] = state
        return PauseExecution(event_id, event_type, payload, state)

    def resolve(self, event_id: str) -> SubAgentState:
        """取出暂停状态。裁决后调用，状态取出即删除。"""
        state = self._pending.pop(event_id, None)
        if state is None:
            raise KeyError(
                f"Event '{event_id}' not found. "
                f"It may have already been resolved or expired."
            )
        return state

    @property
    def pending_count(self) -> int:
        return len(self._pending)


# 全局单例
_bus: EventBus | None = None


def get_bus() -> EventBus:
    global _bus
    if _bus is None:
        _bus = EventBus()
    return _bus
```

- [ ] **Step 2: Verify syntax**

```bash
python -c "import ast; ast.parse(open('subagents/event_bus.py').read()); print('OK')"
```

- [ ] **Step 3: Commit**

```bash
git add subagents/event_bus.py
git commit -m "feat: add EventBus with emit/resolve"
```

---

### Task 4: Modify `subagents/runner.py` — permission check + resume

**Files:**
- Modify: `subagents/runner.py`

- [ ] **Step 1: Add permission check before handler.execute()**

In `run()`, after line 70 (`if handler:`) and before line 72 (`try:`), insert the permission check. The tool execution block (lines 65-84) becomes:

```python
            # 执行工具调用
            results = []
            for block in response.content:
                if block.type != "tool_use":
                    continue
                handler = handlers.get(block.name)
                if handler:
                    # ── 权限检查 ──
                    tool_risk = getattr(handler, "risk_level", 4)
                    if tool_risk > spec.max_risk:
                        from subagents.event_bus import get_bus
                        from subagents.events import SubAgentState
                        bus = get_bus()
                        state = SubAgentState(
                            messages=list(messages),
                            spec_name=spec.name,
                            pending_block_id=block.id,
                            pending_block_tool=block.name,
                            pending_block_args=dict(block.input),
                            turns_used=turn,
                        )
                        raise bus.emit("permission_required", {
                            "tool": block.name,
                            "args": dict(block.input),
                            "risk_level": tool_risk,
                            "max_risk": spec.max_risk,
                        }, state)

                    try:
                        result = handler.execute(**block.input)
                        output = str(result.result)
                    except Exception as e:
                        output = f"Error executing {block.name}: {e}"
                else:
                    output = f"Unknown tool: {block.name}"
                results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": output,
                })
            messages.append({"role": "user", "content": results})
```

- [ ] **Step 2: Change loop variable**

Change line 51 from `for _ in range(self.max_turns):` to `for turn in range(self.max_turns):` so `turn` is available for `turns_used` in SubAgentState.

- [ ] **Step 3: Add resume() method**

Add after the `run_concurrent()` method (before `_extract_text`):

```python
    async def resume(self, state: SubAgentState, approved: bool,
                     reason: str = "") -> str:
        """从暂停点恢复执行。

        state 中包含暂停前的消息历史，最后一条是 assistant 消息
        （含待裁决的 tool_use）。恢复时：
        - approved=True: 执行该工具，结果注入 messages
        - approved=False: 注入拒绝消息，子智能体继续推理
        """
        from tools import ToolManager
        from subagents import get_registry

        registry = get_registry()
        spec = registry.get(state.spec_name) if registry else None
        if spec is None:
            raise ValueError(f"Spec '{state.spec_name}' not found in registry")

        mgr = ToolManager()
        tool_names = list(spec.tools)
        tool_schemas = [
            mgr.get_tool_schema(name)
            for name in tool_names
            if name in mgr.tool_classes
        ]
        handlers = {}
        for name in tool_names:
            tool = mgr.create_tool(name)
            if tool:
                handlers[name] = tool
        handlers.pop("subagent", None)
        tool_schemas = [t for t in tool_schemas if t.get("name") != "subagent"]

        messages = state.messages

        # 注入审批结果
        if approved:
            handler = handlers.get(state.pending_block_tool)
            if handler:
                try:
                    result = handler.execute(**state.pending_block_args)
                    result_content = str(result.result)
                except Exception as e:
                    result_content = f"Error executing {state.pending_block_tool}: {e}"
            else:
                result_content = f"Unknown tool: {state.pending_block_tool}"
        else:
            result_content = f"Permission denied by main agent: {reason}"

        messages.append({"role": "user", "content": [{
            "type": "tool_result",
            "tool_use_id": state.pending_block_id,
            "content": result_content,
        }]})

        # 继续循环
        remaining = self.max_turns - state.turns_used
        for _ in range(remaining):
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

            results = []
            for block in response.content:
                if block.type != "tool_use":
                    continue
                handler = handlers.get(block.name)
                if handler:
                    tool_risk = getattr(handler, "risk_level", 4)
                    if tool_risk > spec.max_risk:
                        from subagents.event_bus import get_bus
                        from subagents.events import SubAgentState as _State
                        bus = get_bus()
                        state2 = _State(
                            messages=list(messages),
                            spec_name=spec.name,
                            pending_block_id=block.id,
                            pending_block_tool=block.name,
                            pending_block_args=dict(block.input),
                            turns_used=state.turns_used + 1,
                        )
                        raise bus.emit("permission_required", {
                            "tool": block.name,
                            "args": dict(block.input),
                            "risk_level": tool_risk,
                            "max_risk": spec.max_risk,
                        }, state2)

                    try:
                        result = handler.execute(**block.input)
                        output = str(result.result)
                    except Exception as e:
                        output = f"Error executing {block.name}: {e}"
                else:
                    output = f"Unknown tool: {block.name}"
                results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": output,
                })
            messages.append({"role": "user", "content": results})

        for msg in reversed(messages):
            if msg["role"] == "assistant":
                text = self._extract_text(msg["content"])
                if text:
                    return text
        return "Subagent stopped without final answer."
```

- [ ] **Step 4: Add import at top of file**

After line 9 (`from subagents.spec import SubAgentSpec`), add:

```python
from subagents.events import SubAgentState
```

- [ ] **Step 5: Fix duplicate import in resume()**

The `resume()` method should not re-import `SubAgentState` inside itself (it's already at module level). Remove the `from subagents.events import SubAgentState as _State` line inside `resume()` and use `SubAgentState` directly.

- [ ] **Step 6: Verify syntax**

```bash
python -c "import ast; ast.parse(open('subagents/runner.py').read()); print('OK')"
```

- [ ] **Step 7: Commit**

```bash
git add subagents/runner.py
git commit -m "feat: add permission check and resume method to runner"
```

---

### Task 5: Modify `tools/subagent.py` — catch PauseExecution

**Files:**
- Modify: `tools/subagent.py`

- [ ] **Step 1: Add PauseExecution catch in execute()**

In `execute()`, wrap the `asyncio.run(runner.run(...))` call in a try/except that catches `PauseExecution`. The method becomes:

```python
    def execute(self, subagent_type: str, description: str) -> ToolResult:
        from subagents import get_registry, get_runner
        from subagents.events import PauseExecution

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
        except PauseExecution as pause:
            return ToolResult.success(
                f"<subagent_paused>\n"
                f"  event_id: {pause.event_id}\n"
                f"  event_type: {pause.event_type}\n"
                f"  subagent: {subagent_type}\n"
                f"  tool: {pause.payload.get('tool')}\n"
                f"  args: {pause.payload.get('args')}\n"
                f"  risk_level: L{pause.payload.get('risk_level')}\n"
                f"  max_risk: L{pause.payload.get('max_risk')}\n"
                f"</subagent_paused>\n\n"
                f"Call resolve_event(event_id=\"{pause.event_id}\", approved=True/False) "
                f"to approve or deny this operation."
            )
        except Exception as e:
            return ToolResult.fail(f"Subagent error: {e}")
```

- [ ] **Step 2: Verify syntax**

```bash
python -c "import ast; ast.parse(open('tools/subagent.py').read()); print('OK')"
```

- [ ] **Step 3: Commit**

```bash
git add tools/subagent.py
git commit -m "feat: catch PauseExecution in SubagentTool, return paused XML"
```

---

### Task 6: Create `tools/resolve_event.py`

**Files:**
- Create: `tools/resolve_event.py`

- [ ] **Step 1: Write the file**

```python
"""ResolveEvent tool — 主智能体裁决子智能体上报的事件。"""

import asyncio

from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult


class ResolveEventArgs(BaseModel):
    event_id: str = Field(
        description="要裁决的事件 ID，来自子智能体 paused 消息中的 event_id"
    )
    approved: bool = Field(
        description="是否批准该操作"
    )
    reason: str = Field(
        default="",
        description="拒绝原因（approved=false 时填写）"
    )


class ResolveEventTool(BaseTool):
    """主智能体通过此工具裁决子智能体上报的权限事件。

    调用形式：
      resolve_event(event_id="evt_001", approved=True)
      resolve_event(event_id="evt_001", approved=False, reason="危险操作")

    流程：
      1. 从 EventBus 取出 SubAgentState
      2. 调用 runner.resume(state, approved, reason) 恢复执行
      3. 返回子智能体继续执行后的最终结果
    """

    name = "resolve_event"
    description = (
        "裁决子智能体上报的权限事件。"
        "当子智能体暂停并返回 <subagent_paused> 时，"
        "用此工具批准或拒绝请求的操作。"
    )
    args_schema = ResolveEventArgs
    risk_level: int = 2
    checkpointable: bool = True

    def validate_args(self, **kwargs) -> str | None:
        event_id = kwargs.get("event_id", "").strip()
        if not event_id:
            return "event_id is required"
        return None

    def execute(self, event_id: str, approved: bool,
                reason: str = "") -> ToolResult:
        from subagents.event_bus import get_bus
        from subagents import get_runner

        bus = get_bus()
        try:
            state = bus.resolve(event_id)
        except KeyError as e:
            return ToolResult.fail(str(e))

        runner = get_runner()
        if runner is None:
            return ToolResult.fail(
                "Sub-agent system not initialized."
            )

        try:
            output = asyncio.run(runner.resume(state, approved, reason))
            return ToolResult.success(output)
        except Exception as e:
            return ToolResult.fail(f"Resume error: {e}")
```

- [ ] **Step 2: Verify syntax**

```bash
python -c "import ast; ast.parse(open('tools/resolve_event.py').read()); print('OK')"
```

- [ ] **Step 3: Commit**

```bash
git add tools/resolve_event.py
git commit -m "feat: add ResolveEventTool for subagent event resolution"
```

---

### Task 7: Register ResolveEventTool in tools/__init__.py

**Files:**
- Modify: `tools/__init__.py`

- [ ] **Step 1: Add import and __all__ entry**

Add import (after the existing SubagentTool import on line 25):

```python
from .resolve_event import ResolveEventTool
```

Add to `__all__` list (after `"SubagentTool"`):

```python
"SubagentTool", "ResolveEventTool",
```

- [ ] **Step 2: Verify import resolves**

```bash
python -c "from tools import TOOLS; names = [t['name'] for t in TOOLS]; assert 'resolve_event' in names, f'missing, got: {names}'; print('OK')"
```

- [ ] **Step 3: Commit**

```bash
git add tools/__init__.py
git commit -m "feat: register ResolveEventTool in tools"
```

---

### Task 8: Integration verification

**Files:**
- None (verification only)

- [ ] **Step 1: Full import chain**

```bash
python -c "
from subagents import init_subagents, SubAgentSpec, get_registry, get_runner
from subagents.events import PauseExecution, SubAgentState
from subagents.event_bus import get_bus
from tools.subagent import SubagentTool
from tools.resolve_event import ResolveEventTool
print('All imports OK')
"
```

- [ ] **Step 2: End-to-end pause-resume flow**

```bash
python -c "
from subagents import init_subagents, SubAgentSpec, get_registry, get_runner
from subagents.event_bus import get_bus
import asyncio

# Setup: register a subagent with max_risk=2, give it bash (risk=4)
spec = SubAgentSpec(
    name='test_helper',
    description='test',
    system_prompt='You are a test helper. Reply: DONE',
    tools=['bash'],
    max_risk=2,
)
init_subagents([spec])

# Verify bus starts empty
bus = get_bus()
assert bus.pending_count == 0, f'Expected 0 pending, got {bus.pending_count}'

# Now simulate what happens when subagent runs and LLM calls bash:
# The runner would check risk_level(4) > max_risk(2) → emit + PauseExecution
# Since we can't easily run the full LLM loop here, verify the types
from subagents.events import SubAgentState, PauseExecution

state = SubAgentState(
    messages=[],
    spec_name='test_helper',
    pending_block_id='call_001',
    pending_block_tool='bash',
    pending_block_args={'command': 'ls'},
    turns_used=0,
)
pe = bus.emit('permission_required', {'tool': 'bash', 'risk_level': 4, 'max_risk': 2}, state)
assert bus.pending_count == 1

# Resolve: deny
resolved = bus.resolve(pe.event_id)
assert bus.pending_count == 0
assert resolved.spec_name == 'test_helper'

print('End-to-end flow OK')
"
```

- [ ] **Step 3: Verify tool schemas include both tools**

```bash
python -c "
from tools import TOOLS
names = {t['name'] for t in TOOLS}
assert 'subagent' in names
assert 'resolve_event' in names
print(f'Tool names OK: {names}')
"
```
```

