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
        state.event_id = event_id
        self._pending[event_id] = state
        return PauseExecution(event_id, event_type, payload, state)

    def emit_with_id(self, event_id: str, event_type: str, payload: dict,
                     state: SubAgentState) -> PauseExecution:
        """使用预生成的 event_id 触发事件（确保 checkpoint 和 bus 用同一 ID）。"""
        state.event_id = event_id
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
