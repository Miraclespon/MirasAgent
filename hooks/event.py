from enum import Enum


class Event(Enum):
    # ── 观察型 ──
    ON_USER_PROMPT = "on_user_prompt"
    ON_LLM_START = "on_llm_start"
    ON_LLM_END = "on_llm_end"
    ON_TOOL_START = "on_tool_start"
    ON_TOOL_END = "on_tool_end"
    ON_TOOL_ERROR = "on_tool_error"
    ON_LLM_ERROR = "on_llm_error"

    # ── 拦截型 ──
    PRE_TOOL_USE = "pre_tool_use"
    ON_STOP = "on_stop"
