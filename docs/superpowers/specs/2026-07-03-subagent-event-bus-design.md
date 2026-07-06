# Sub-Agent 事件总线暂停-恢复协议

## 概述

在子智能体内部增加事件总线机制：执行中遇到权限/超时/需要澄清等事件时，暂停执行、上报主智能体、等待裁决后恢复。不引入文件 IO、收件箱或独立线程。

## 核心协议

一条流程：

```
子智能体执行 → 遇到需要主智能体裁决的事件
→ 抛 PauseExecution(event_id, type, payload, state)
→ SubagentTool 捕获，存 pending_events[event_id]
→ 返回 ToolResult.paused(xml) 给主 LLM
→ 主 LLM 看到 <subagent_paused> → 权限桥/用户决策
→ 主 LLM 调 resolve_event(event_id, approved, reason)
→ ResolveEventTool 取出状态 → runner.resume(state, result)
→ 子智能体从暂停点继续，审批结果注入 messages
```

## 新增模块

### 1. `subagents/events.py` — 事件数据类 + PauseExecution

```python
from dataclasses import dataclass, field

class PauseExecution(Exception):
    """子智能体暂停信号。runner 抛，SubagentTool 捕获。"""
    def __init__(self, event_id: str, event_type: str,
                 payload: dict, state: SubAgentState):
        self.event_id = event_id
        self.event_type = event_type
        self.payload = payload
        self.state = state


@dataclass
class SubAgentState:
    """暂停时的完整执行上下文，用于恢复。"""
    messages: list[dict]
    spec_name: str
    pending_block_tool: str
    pending_block_args: dict

@dataclass  
class EventResult:
    """主智能体对事件的裁决结果。"""
    event_id: str
    approved: bool
    reason: str = ""
```

### 2. `subagents/event_bus.py` — 事件总线

```python
import uuid
from subagents.events import PauseExecution, SubAgentState

class EventBus:
    """子智能体事件总线。不做异步通信，只做结构化暂停。"""

    def __init__(self):
        self.pending: dict[str, SubAgentState] = {}

    def emit(self, event_type: str, payload: dict,
             state: SubAgentState) -> PauseExecution:
        """触发事件 → 存状态 → 抛暂停异常。"""
        event_id = f"evt_{uuid.uuid4().hex[:8]}"
        self.pending[event_id] = state
        return PauseExecution(event_id, event_type, payload, state)

    def resolve(self, event_id: str, approved: bool, reason: str = ""
                ) -> SubAgentState:
        """取出暂停状态，归还给调用者用于恢复。"""
        state = self.pending.pop(event_id, None)
        if state is None:
            raise KeyError(f"Event '{event_id}' not found")
        return state
```

### 3. `tools/resolve_event.py` — 裁决工具

```python
class ResolveEventArgs(BaseModel):
    event_id: str = Field(description="要裁决的事件 ID，来自 <subagent_paused> 中的 event_id")
    approved: bool = Field(description="是否批准")
    reason: str = Field(default="", description="拒绝原因（批准时可选）")

class ResolveEventTool(BaseTool):
    name = "resolve_event"
    description = "裁决子智能体上报的事件。批准或拒绝子智能体暂停时请求的操作。"
    risk_level = 2
    checkpointable = True

    def execute(self, event_id: str, approved: bool, reason: str = ""
                ) -> ToolResult:
        from subagents.event_bus import _bus  # 全局单例
        try:
            state = _bus.resolve(event_id, approved, reason)
        except KeyError as e:
            return ToolResult.fail(str(e))

        runner = get_runner()
        result = asyncio.run(runner.resume(state, approved, reason))
        return ToolResult.success(result)
```

### 4. Runner 变更

- `run()` 中在 `handler.execute()` 前加权限检查
- 权限不足时调 `bus.emit()` → 抛 `PauseExecution`
- 新增 `resume(state, approved, reason)` 方法：从暂停状态恢复执行

### 5. SubagentTool 变更

- `execute()` 中捕获 `PauseExecution`
- 将暂停事件格式化为 XML 返回给主 LLM

### 6. SubAgentSpec 变更

- 新增字段：`max_risk: int = 2`（子智能体 auto_approve 上限，超限触发事件上报）

## 不变的部分

- registry、spec（只加字段）、config、prompt section、main.py init
- 文件数：events.py + event_bus.py + tools/resolve_event.py，修改 runner.py + tools/subagent.py + spec.py
