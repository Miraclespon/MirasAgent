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
