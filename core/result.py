from __future__ import annotations
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import List, Dict, Any, Optional

from agent.protocol.task import Task, TaskStatus


class AgentActionType(Enum):
    """表示不同 agent 动作类型的枚举。"""
    TOOL_USE = "tool_use"
    THINKING = "thinking"
    FINAL_ANSWER = "final_answer"


@dataclass
class ToolResult:
    """
    表示工具使用的结果。

    属性：
        tool_name: 所使用的工具名称
        input_params: 传递给工具的参数
        output: 工具的输出
        status: 工具执行的状态（成功/错误）
        error_message: 工具执行失败时的错误消息
        execution_time: 执行工具所花费的时间
    """
    tool_name: str
    input_params: Dict[str, Any]
    output: Any
    status: str
    error_message: Optional[str] = None
    execution_time: float = 0.0


@dataclass
class AgentAction:
    """
    表示 agent 执行的某个动作。

    属性：
        id: 动作的唯一标识符
        agent_id: 执行动作的 agent 的 ID
        agent_name: 执行动作的 agent 的名称
        action_type: 动作类型（工具使用、思考、最终回答）
        content: 动作的内容（思考内容、最终回答内容）
        tool_result: 如果 action_type 为 TOOL_USE，则为工具使用详情
        timestamp: 动作执行的时间
    """
    agent_id: str
    agent_name: str
    action_type: AgentActionType
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    content: str = ""
    tool_result: Optional[ToolResult] = None
    thought: Optional[str] = None
    timestamp: float = field(default_factory=time.time)


@dataclass
class AgentResult:
    """
    表示 agent 执行的结果。

    属性：
        final_answer: agent 提供的最终答案
        step_count: agent 执行的步数
        status: 执行的状态（成功/错误）
        error_message: 执行失败时的错误消息
    """
    final_answer: str
    step_count: int
    status: str = "success"
    error_message: Optional[str] = None

    @classmethod
    def success(cls, final_answer: str, step_count: int) -> "AgentResult":
        """创建成功结果"""
        return cls(final_answer=final_answer, step_count=step_count)

    @classmethod
    def error(cls, error_message: str, step_count: int = 0) -> "AgentResult":
        """创建错误结果"""
        return cls(
            final_answer=f"Error: {error_message}",
            step_count=step_count,
            status="error",
            error_message=error_message
        )

    @property
    def is_error(self) -> bool:
        """检查结果是否表示错误"""
        return self.status == "error"