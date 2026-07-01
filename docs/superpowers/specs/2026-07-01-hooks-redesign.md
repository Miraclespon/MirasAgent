# Hooks 系统设计

## 动机

agent loop 的生命周期中有多个可观测节点（LLM 调用前/后、工具执行前/后、agent 停止等）。hooks 系统让这些节点可扩展——你可以在不修改 agent loop 的情况下插入行为。

## 核心概念

### 两种 Hook：观察 vs 拦截

**观察型（observer）** — 旁路记录，不影响流程。

注册到某个事件上的所有观察者回调都会被执行，返回值被忽略。即使某个观察者抛出异常，也不影响后面的回调或正常的 agent loop。用途：日志、统计、监控、审计。

**拦截型（interceptor）** — 中间人检查，可以截停。

注册到某个事件上的拦截者回调按优先级排序执行，任一拦截者返回非 None（字符串）即停止后续拦截者，该字符串就是阻断原因。用途：权限检查、高危命令拦截、需要用户确认的操作。

一条原则：拦截型只做"放行还是阻断"的判断，不做日志输出——日志由观察型负责。两者分离的好处是，添加一个日志 hook 不会意外阻断流程，添加一个权限检查不用操心日志重复。

### 事件生命周期

典型的 agent loop 一轮产生的事件顺序：

```
[用户输入]
  → ON_USER_PROMPT（观察）
  → ON_LLM_START（观察）
  → [LLM API 调用]
  → ON_LLM_END（观察） / ON_LLM_ERROR（观察）
  → [解析 response，遍历 tool_use]
      → PRE_TOOL_USE（拦截）
      → [权限通过]
          → ON_TOOL_START（观察）
          → [工具执行]
          → ON_TOOL_END（观察） / ON_TOOL_ERROR（观察）
      → [权限不通过] → 跳过该工具，继续下一个
  → [所有 tool 处理完毕]
  → ON_STOP（拦截）
  → [可以在此拦截并强制继续一轮]
```

### 事件定义

| 事件 | 类型 | 触发时机 |
|------|------|---------|
| `ON_USER_PROMPT` | 观察 | 用户输入到达 agent_loop |
| `ON_LLM_START` | 观察 | 调用 LLM API 之前 |
| `ON_LLM_END` | 观察 | LLM API 返回之后 |
| `ON_LLM_ERROR` | 观察 | LLM API 抛出异常 |
| `PRE_TOOL_USE` | 拦截 | 每个 tool_use 执行前 |
| `ON_TOOL_START` | 观察 | 工具开始执行 |
| `ON_TOOL_END` | 观察 | 工具执行成功 |
| `ON_TOOL_ERROR` | 观察 | 工具执行异常 |
| `ON_STOP` | 拦截 | agent 停止（stop_reason != tool_use） |

### 优先级

每个 hook 在注册时可以指定 `priority`（整数，默认 0）。数值越小越先执行。

对于拦截型，优先级有意义——高优先级的拦截者先运行，先返回阻断的就终止链。对于观察型，优先级只决定回调的执行顺序，不影响结果。

典型配置：

```
PRE_TOOL_USE:
  priority=0   日志打印（观察，旁路记录工具名和参数）
  priority=100 权限检查（拦截，可能阻断执行）
```

### 注册与调用

系统有一个全局单例 `hooks_registry`（在 `hooks/__init__.py` 中），启动时调用一次 `load_defaults()` 注册所有内置 hook。

```python
from hooks import hooks_registry, load_defaults, Event

# 启动时注册内置 hook
load_defaults()

# agent loop 中按事件触发
hooks_registry.observe(Event.ON_LLM_START, system=system, messages=messages)
blocked = hooks_registry.intercept(Event.PRE_TOOL_USE, block=block)
```

### 两种通道互相独立

observer 和 interceptor 在内部用完全不同的 dict 存储，互不干扰：

- `observe(event)` 只触发注册到该事件的 observer，不触发 interceptor
- `intercept(event)` 只触发注册到该事件的 interceptor，不触发 observer

同一个事件可以同时注册 observer 和 interceptor。例如 `PRE_TOOL_USE`：
- observer（priority 0）打印"即将执行工具 X"
- interceptor（priority 100）检查是否允许执行

两者独立触发，各自负责各自的事。
