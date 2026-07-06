# Hooks 重构实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将单文件 `hooks.py` 重构为 `hooks/` 包，分离观察型和拦截型，补齐生命周期事件。

**Architecture:** `HookRegistry` 类管理两个独立通道（observers/interceptors），用 `Event` Enum 替代字符串事件名。每个回调放在自己的模块中，通过 `hooks/__init__.py` 统一注册。`permission.py` 保持独立，通过 `permission_bridge.py` 桥接。

**Tech Stack:** Python 3.12+, 无新依赖。

---

### Task 1: 创建 Event Enum

**Files:**
- Create: `hooks/event.py`

**说明：** 定义所有事件常量，观察型和拦截型使用同一个 Enum。

- [ ] **Step 1: 创建 `hooks/event.py`**

```python
from enum import Enum


class Event(Enum):
    # ── 观察型 ──
    ON_USER_PROMPT = "on_user_prompt"
    ON_LLM_START = "on_llm_start"
    ON_LLM_END = "on_llm_end"
    ON_TOOL_START = "on_tool_start"
    ON_TOOL_END = "on_tool_end"
    ON_TOOL_ERROR = "on_tool_error"

    # ── 拦截型 ──
    PRE_TOOL_USE = "pre_tool_use"
    ON_STOP = "on_stop"
```

- [ ] **Step 2: 验证导入**

Run: `python -c "from hooks.event import Event; print(list(Event))"`

Expected: 8 个事件全部列出，无报错。

- [ ] **Step 3: 提交**

```bash
git add hooks/event.py
git commit -m "feat(hooks): add Event enum"
```

---

### Task 2: 创建 HookRegistry 类

**Files:**
- Create: `hooks/registry.py`

**说明：** observers 和 interceptors 用独立 dict 存储，支持优先级排序。

- [ ] **Step 1: 创建 `hooks/registry.py`**

```python
from collections.abc import Callable
from hooks.event import Event


class HookRegistry:
    """Hook registry with separate observer and interceptor channels.

    - Observers: fire all callbacks, return values ignored.
    - Interceptors: fire in priority order, first non-None return stops the chain.
    """

    def __init__(self):
        self._observers: dict[Event, list[tuple[int, Callable]]] = {}
        self._interceptors: dict[Event, list[tuple[int, Callable]]] = {}

    # ── Registration ──

    def add_observer(self, event: Event, callback: Callable, priority: int = 0):
        self._observers.setdefault(event, []).append((priority, callback))
        self._observers[event].sort(key=lambda x: x[0])

    def add_interceptor(self, event: Event, callback: Callable, priority: int = 0):
        self._interceptors.setdefault(event, []).append((priority, callback))
        self._interceptors[event].sort(key=lambda x: x[0])

    # ── Firing ──

    def observe(self, event: Event, **kwargs):
        for _, cb in self._observers.get(event, []):
            cb(**kwargs)

    def intercept(self, event: Event, **kwargs) -> str | None:
        for _, cb in self._interceptors.get(event, []):
            result = cb(**kwargs)
            if result is not None:
                return str(result)
        return None
```

- [ ] **Step 2: 验证**

Run:
```python
from hooks.event import Event
from hooks.registry import HookRegistry

r = HookRegistry()
events_seen = []

r.add_observer(Event.ON_TOOL_START, lambda **kw: events_seen.append("obs1"), priority=0)
r.add_observer(Event.ON_TOOL_START, lambda **kw: events_seen.append("obs2"), priority=10)

r.observe(Event.ON_TOOL_START, block="test")
assert events_seen == ["obs1", "obs2"], f"got {events_seen}"

r.add_interceptor(Event.PRE_TOOL_USE, lambda **kw: None, priority=0)
r.add_interceptor(Event.PRE_TOOL_USE, lambda **kw: "blocked", priority=10)

result = r.intercept(Event.PRE_TOOL_USE, block="test")
assert result == "blocked"

print("all tests pass")
```
Expected: "all tests pass"

- [ ] **Step 3: 提交**

```bash
git add hooks/registry.py
git commit -m "feat(hooks): add HookRegistry class"
```

---

### Task 3: 创建 hooks 包入口

**Files:**
- Create: `hooks/__init__.py`
- Create: `hooks/observers/__init__.py`（空）
- Create: `hooks/interceptors/__init__.py`（空）

- [ ] **Step 1: 创建目录和空 `__init__.py`**

```bash
mkdir -p hooks/observers hooks/interceptors
touch hooks/observers/__init__.py hooks/interceptors/__init__.py
```

- [ ] **Step 2: 创建 `hooks/__init__.py`**

```python
"""Hooks system — observer (fire-and-forget) and interceptor (can block) callbacks."""

from hooks.event import Event
from hooks.registry import HookRegistry

# Singleton
registry = HookRegistry()


def load_defaults():
    """Register all built-in hooks."""
    from hooks.observers.llm_logger import register as reg_llm
    from hooks.observers.tool_logger import register as reg_tool
    from hooks.interceptors.permission_bridge import register as reg_perm
    from hooks.interceptors.stop_inject import register as reg_stop
    reg_llm(registry)
    reg_tool(registry)
    reg_perm(registry)
    reg_stop(registry)


__all__ = ["Event", "HookRegistry", "registry", "load_defaults"]
```

- [ ] **Step 3: 验证**

Run: `python -c "from hooks import registry, Event, load_defaults; load_defaults(); print('OK')"`

Expected: "OK"

注意：此时 `load_defaults()` 会报 `ModuleNotFoundError`，因为 observer/interceptor 模块还没创建。这是预期的——步骤 3 的验证改为 `from hooks import Event, HookRegistry, registry` 即可。

- [ ] **Step 4: 提交**

```bash
git add hooks/__init__.py hooks/observers/__init__.py hooks/interceptors/__init__.py
git commit -m "feat(hooks): add package entry point"
```

---

### Task 4: 创建 observer 回调

**Files:**
- Create: `hooks/observers/llm_logger.py`
- Create: `hooks/observers/tool_logger.py`

- [ ] **Step 1: 创建 `hooks/observers/llm_logger.py`**

对应 spec 中的：
- `ON_LLM_START` — 记录 LLM 调用开始
- `ON_LLM_END` — 记录 LLM 调用结束

```python
"""LLM 调用观察者：记录 LLM 调用的开始和结束。"""

from hooks.event import Event
from hooks.registry import HookRegistry


def on_llm_start(**kwargs):
    system = kwargs.get("system", "")
    messages = kwargs.get("messages", [])
    print(f"\033[90m[HOOK] LLM call start: system={len(system)}ch, messages={len(messages)}msgs\033[0m")


def on_llm_end(**kwargs):
    response = kwargs.get("response", None)
    if response is None:
        return
    reason = getattr(response, "stop_reason", "?")
    usage = getattr(response, "usage", None)
    report = f"[HOOK] LLM call end: stop_reason={reason}"
    if usage:
        input_tokens = getattr(usage, "input_tokens", 0)
        output_tokens = getattr(usage, "output_tokens", 0)
        report += f", in={input_tokens} out={output_tokens}"
    print(f"\033[90m{report}\033[0m")


def register(reg: HookRegistry):
    reg.add_observer(Event.ON_LLM_START, on_llm_start, priority=0)
    reg.add_observer(Event.ON_LLM_END, on_llm_end, priority=0)
```

- [ ] **Step 2: 创建 `hooks/observers/tool_logger.py`**

对应 spec 中的：
- `PRE_TOOL_USE` — 记录工具调用日志（观察型，不阻断）
- `ON_TOOL_START` — 工具开始执行的日志
- `ON_TOOL_END` — 大输出告警
- `ON_TOOL_ERROR` — 错误上报

```python
"""工具调用观察者：日志、大输出告警、错误记录。"""

from hooks.event import Event
from hooks.registry import HookRegistry


def log_tool_use(**kwargs):
    """记录即将执行的工具及其参数（观察型，优先级 0，先于权限检查打印）"""
    block = kwargs.get("block")
    if block is None:
        return
    args_preview = str(list(getattr(block, "input", {}).values())[:2])[:60]
    print(f"\033[90m[HOOK] {block.name}({args_preview})\033[0m")


def on_tool_start(**kwargs):
    block = kwargs.get("block")
    if block is None:
        return
    print(f"\033[90m[HOOK] {block.name} executing\033[0m")


def on_tool_end(**kwargs):
    """工具执行结束，检查是否有大输出"""
    block = kwargs.get("block")
    result = kwargs.get("result")
    if result is None:
        return
    output = str(result.result) if hasattr(result, "result") else str(result)
    if len(output) > 100000:
        print(f"\033[33m[HOOK] Large output from {block.name}: {len(output)} chars\033[0m")


def on_tool_error(**kwargs):
    block = kwargs.get("block")
    error = kwargs.get("error")
    print(f"\033[31m[HOOK] {block.name} error: {error}\033[0m")


def register(reg: HookRegistry):
    reg.add_observer(Event.PRE_TOOL_USE, log_tool_use, priority=0)    # 先于 permission 打印
    reg.add_observer(Event.ON_TOOL_START, on_tool_start, priority=0)
    reg.add_observer(Event.ON_TOOL_END, on_tool_end, priority=0)
    reg.add_observer(Event.ON_TOOL_ERROR, on_tool_error, priority=0)
```

注意：`PRE_TOOL_USE` 同时注册在 observer（此文件）和 interceptor（permission_bridge.py）两个通道中。observer 负责打印日志，interceptor 负责权限检查，互不干扰。

- [ ] **Step 3: 验证**

Run: `python -c "from hooks import registry; from hooks.observers.tool_logger import register; register(registry); registry.observe(Event.ON_TOOL_END, block=type('obj',(),{'name':'test'})(), result=type('obj',(),{'result':'ok'})()); print('OK')"`

Expected: 打印 `[HOOK] test executing` + `OK`（如果 PRE_TOOL_USE 也注册了会多一行日志）

- [ ] **Step 4: 提交**

```bash
git add hooks/observers/llm_logger.py hooks/observers/tool_logger.py
git commit -m "feat(hooks): add observer callbacks (llm_logger, tool_logger)"
```

---

### Task 5: 创建 interceptor 回调

**Files:**
- Create: `hooks/interceptors/permission_bridge.py`
- Create: `hooks/interceptors/stop_inject.py`

- [ ] **Step 1: 创建 `hooks/interceptors/permission_bridge.py`**

桥接到独立 `permission.py` 模块。

```python
"""权限检查拦截器 — 桥接到独立 permission.py 模块。"""

from hooks.event import Event
from hooks.registry import HookRegistry
from permission import check_permission


def permission_hook(**kwargs) -> str | None:
    block = kwargs.get("block")
    if block is None:
        return None
    allowed = check_permission(block)
    return None if allowed else f"Permission denied: {block.name}"


def register(reg: HookRegistry):
    reg.add_interceptor(Event.PRE_TOOL_USE, permission_hook, priority=100)
```

- [ ] **Step 2: 创建 `hooks/interceptors/stop_inject.py`**

对应 spec 中的 `ON_STOP` 事件，打印摘要并返回 force 消息（当前 `summary_hook` 的行为）。

```python
"""Agent 停止拦截器：打印本轮摘要，可返回 force 消息强制继续。"""

from hooks.event import Event
from hooks.registry import HookRegistry


def summary_hook(**kwargs) -> str | None:
    """Agent 即将停止时触发。目前不阻断，只打印统计。"""
    messages = kwargs.get("messages", [])
    tool_count = sum(
        1 for m in messages
        for b in (m.get("content") if isinstance(m.get("content"), list) else [])
        if isinstance(b, dict) and b.get("type") == "tool_result"
    )
    print(f"\033[90m[HOOK] Stop: session used {tool_count} tool calls\033[0m")
    return None  # 不阻断停止


def register(reg: HookRegistry):
    reg.add_interceptor(Event.ON_STOP, summary_hook, priority=0)
```

- [ ] **Step 3: 验证**

Run: `python -c "from hooks import registry, load_defaults; load_defaults(); print('all hooks registered OK')"`

Expected: "all hooks registered OK"（无报错）

- [ ] **Step 4: 提交**

```bash
git add hooks/interceptors/permission_bridge.py hooks/interceptors/stop_inject.py
git commit -m "feat(hooks): add interceptor callbacks (permission_bridge, stop_inject)"
```

---

### Task 6: 更新 main.py

**Files:**
- Modify: `main.py`

**改动说明：** 
1. 导入从 `hooks` 改为 `hooks.registry` + `hooks` 包
2. `trigger_hooks` 替换为 `registry.observe` / `registry.intercept`
3. `load_hooks()` 替换为 `load_defaults()`
4. LLM 调用前后插入 `ON_LLM_START` / `ON_LLM_END`
5. `PostToolUse` 改为 `ON_TOOL_END`（加上 `result` 参数）
6. 工具执行外层用 try/except 捕获异常，触发 `ON_TOOL_ERROR`

- [ ] **Step 1: 更新导入**

将 `main.py` 第 6 行：
```python
from hooks import load_hooks, trigger_hooks
```
改为：
```python
from hooks import registry, load_defaults, Event
```

- [ ] **Step 2: 替换 `load_hooks()`**

将第 201 行的：
```python
load_hooks()
```
改为：
```python
load_defaults()
```

- [ ] **Step 3: 插入 LLM start/end hook**

在 `main.py` 第 88 行（`try:` 之前）插入：
```python
        registry.observe(Event.ON_LLM_START, system=system, messages=messages)
```

在第 97 行（`reactive_retries = 0` 之后）插入：
```python
        registry.observe(Event.ON_LLM_END, system=system, messages=messages, response=response)
```

所以 LLM 调用区域变为：
```python
        registry.observe(Event.ON_LLM_START, system=system, messages=messages)
        try:
            response = client.messages.create(...)
            reactive_retries = 0
        except ...: ...
        registry.observe(Event.ON_LLM_END, system=system, messages=messages, response=response)
```

- [ ] **Step 4: 替换 `trigger_hooks("Stop", messages)`**

第 116 行：
```python
            force = trigger_hooks("Stop", messages)
```
改为：
```python
            force = registry.intercept(Event.ON_STOP, messages=messages)
```

- [ ] **Step 5: 替换 `trigger_hooks("PreToolUse", block)`**

第 148 行：
```python
            blocked = trigger_hooks("PreToolUse", block)
```
改为：
```python
            blocked = registry.intercept(Event.PRE_TOOL_USE, block=block)
```

- [ ] **Step 6: 替换 `trigger_hooks("PostToolUse", block, content)` 并添加 try/except**

将第 162-184 行的工具执行区域从：
```python
            else:  # 同步工具调用
                result = execute_tool(block, mgr)
                ...
                trigger_hooks("PostToolUse", block, content)
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": content})
```
改为：
```python
            else:  # 同步工具调用
                registry.observe(Event.ON_TOOL_START, block=block)
                try:
                    result = execute_tool(block, mgr)
                except Exception as e:
                    registry.observe(Event.ON_TOOL_ERROR, block=block, error=e)
                    raise
                ...
                registry.observe(Event.ON_TOOL_END, block=block, result=result)
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": content})
```

- [ ] **Step 7: 验证运行**

Run: `python -c "from main import agent_loop; print('import OK')"`（使用 conda 环境）

Expected: "import OK" 无报错。

- [ ] **Step 8: 提交**

```bash
git add main.py
git commit -m "refactor(main): switch from trigger_hooks to HookRegistry"
```

---

### Task 7: 删除旧 hooks.py

**Files:**
- Delete: `hooks.py`

- [ ] **Step 1: 删除旧文件**

```bash
git rm hooks.py
```

- [ ] **Step 2: 检查是否有其他文件引用 `hooks.py`**

```bash
grep -r "from hooks import\|from hooks\.py\|import hooks" --include="*.py" . | grep -v "hooks/" | grep -v "__pycache__"
```

Expected: 只有 `hooks/__init__.py` 内部引用，或没有输出。

- [ ] **Step 3: 验证 `load_defaults()` 完整流程**

Run: `python -c "from hooks import registry, load_defaults; load_defaults(); print('hooks loaded OK')"`

Expected: "hooks loaded OK"

- [ ] **Step 4: 提交**

```bash
git rm hooks.py
git commit -m "refactor(hooks): remove old hooks.py"
```

---

### Task 8: 全局验证

- [ ] **Step 1: 验证全部导入**

Run: `python -c "from hooks import Event, HookRegistry, registry, load_defaults; load_defaults(); print('ALL OK')"`

Expected: "ALL OK"

- [ ] **Step 2: 验证 demo 不受影响**

Run: `python -m test.compact.demo 2>&1 | tail -5`

Expected: demo 正常运行（hook 改动不影响上下文压缩）。

- [ ] **Step 3: 提交最终状态**

```bash
git add -A
git commit -m "chore: finalize hooks refactor"
```
