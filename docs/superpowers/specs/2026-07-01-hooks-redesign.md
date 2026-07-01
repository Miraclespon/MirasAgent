# Hooks 模块重构设计

## 动机

当前 hooks 模块是单文件，观察型和拦截型混在一起，所有事件共用同一套触发机制（`trigger_hooks` 遇非 None 返回就中断）。需要：

1. 将观察型和拦截型明确分离——观察型全触发不关心返回值，拦截型遇阻断直接停止
2. 补齐生命周期事件，特别是 LLM 和工具的 start/end/error
3. 采用 Event Enum 代替魔数字符串
4. 将 `hooks.py` 单文件拆为 `hooks/` 包

## 目录结构

```
hooks/
├── __init__.py       # 导出 registry 单例
├── registry.py       # HookRegistry 类
├── observers/        # 观察型回调
│   ├── __init__.py
│   ├── llm_logger.py      # on_llm_start / on_llm_end
│   └── tool_logger.py     # on_tool_start / on_tool_end / on_tool_error
└── interceptors/     # 拦截型回调
    ├── __init__.py
    ├── permission_bridge.py  # 桥接到独立 permission.py
    └── stop_inject.py        # on_stop
```

`permission.py` 保持独立模块，不纳入 hooks 包。

## Event Enum

```python
from enum import Enum

class Event(Enum):
    # 观察型
    ON_USER_PROMPT = "on_user_prompt"
    ON_LLM_START   = "on_llm_start"
    ON_LLM_END     = "on_llm_end"
    ON_TOOL_START  = "on_tool_start"
    ON_TOOL_END    = "on_tool_end"
    ON_TOOL_ERROR  = "on_tool_error"

    # 拦截型
    PRE_TOOL_USE   = "pre_tool_use"
    ON_STOP        = "on_stop"
```

## HookRegistry API

```python
class HookRegistry:
    def add_observer(self, event: Event, callback: Callable, priority: int = 0):
        """观察型：注册回调，触发时全部执行，不关心返回值。"""

    def add_interceptor(self, event: Event, callback: Callable, priority: int = 0):
        """拦截型：注册回调，按优先级正序执行，任一返回非 None 即阻断。"""

    def observe(self, event: Event, **kwargs):
        """触发所有观察者，忽略返回值。"""

    def intercept(self, event: Event, **kwargs) -> str | None:
        """触发所有拦截者，遇非 None 返回立即停止，返回该值。"""
```

- observers 和 interceptors 内部用不同的 dict 存储
- priority 越小越先执行（如 log hook priority=0 先打印日志，permission hook priority=100 再做权限判断）

## 事件参数

| 事件 | 参数 | 触发位置 |
|------|------|---------|
| `ON_USER_PROMPT` | `query: str` | 用户输入到达 |
| `ON_LLM_START` | `system: str, messages: list` | `client.messages.create()` 前 |
| `ON_LLM_END` | `system: str, messages: list, response: Message` | API 返回后 |
| `PRE_TOOL_USE` | `block: ToolUseBlock` | tool_use 处理前 |
| `ON_TOOL_START` | `block: ToolUseBlock` | 工具开始执行 |
| `ON_TOOL_END` | `block: ToolUseBlock, result: ToolResult` | 工具执行成功 |
| `ON_TOOL_ERROR` | `block: ToolUseBlock, error: Exception` | 工具执行异常 |
| `ON_STOP` | `messages: list` | `stop_reason != "tool_use"` |

## Agent loop 改动

```python
# LLM 调用前后
registry.observe(Event.ON_LLM_START, system=system, messages=messages)
response = client.messages.create(...)
registry.observe(Event.ON_LLM_END, system=system, messages=messages, response=response)

# 每个 tool_use
for block in response.content:
    if block.type != "tool_use":
        continue
    reason = registry.intercept(Event.PRE_TOOL_USE, block=block)
    if reason:
        results.append({"type": "tool_result", "tool_use_id": block.id, "content": reason})
        continue
    registry.observe(Event.ON_TOOL_START, block=block)
    try:
        result = execute_tool(block, mgr)
        registry.observe(Event.ON_TOOL_END, block=block, result=result)
    except Exception as e:
        registry.observe(Event.ON_TOOL_ERROR, block=block, error=e)
        raise

# Agent 停止
if response.stop_reason != "tool_use":
    force = registry.intercept(Event.ON_STOP, messages=messages)
    if force:
        messages.append({"role": "user", "content": force})
        continue
    return
```

## 迁移对照

| 现在的 hooks.py | 新的 hooks/ |
|----------------|------------|
| `trigger_hooks` | 拆为 `registry.observe` + `registry.intercept` |
| `register_hook("PreToolUse", fn)` | `registry.add_interceptor(Event.PRE_TOOL_USE, fn)` |
| `register_hook("PostToolUse", fn)` | `registry.add_observer(Event.ON_TOOL_END, fn)` |
| `register_hook("Stop", fn)` | `registry.add_interceptor(Event.ON_STOP, fn)` |
| `register_hook("UserPromptSubmit", fn)` | `registry.add_observer(Event.ON_USER_PROMPT, fn)` |
| `load_hooks()` | 各 observer/interceptor 模块自行注册，通过 `hooks/__init__.py` 统一导入 |
| `permission_hook(block)` | `interceptors/permission_bridge.py`（桥接到独立 permission.py） |
| `log_hook(block)` | `observers/tool_logger.py` |
| `large_output_hook(block, output)` | `observers/tool_logger.py` |
| `context_inject_hook(query)` | `observers/tool_logger.py` 或独立文件 |
| `summary_hook(messages)` | `interceptors/stop_inject.py` |

## 现有回调的拆分对应

| 当前回调名 | 类型 | 新文件 | 事件 |
|-----------|------|--------|------|
| `permission_hook` | 拦截 | `interceptors/permission_bridge.py` | `PRE_TOOL_USE` |
| `log_hook` | 观察 | `observers/tool_logger.py` | `PRE_TOOL_USE`（优先级 0） |
| `large_output_hook` | 观察 | `observers/tool_logger.py` | `ON_TOOL_END` |
| `context_inject_hook` | 观察 | `observers/` 下 | `ON_USER_PROMPT` |
| `summary_hook` | 拦截 | `interceptors/stop_inject.py` | `ON_STOP` |
| `on_llm_start`（新增） | 观察 | `observers/llm_logger.py` | `ON_LLM_START` |
| `on_llm_end`（新增） | 观察 | `observers/llm_logger.py` | `ON_LLM_END` |
| `on_tool_error`（新增） | 观察 | `observers/tool_logger.py` | `ON_TOOL_ERROR` |
