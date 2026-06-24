import json

from skills import list_skills
from memory import read_memory_index
from tools import TOOLS
from config import *
from tools import TOOLS

# -------------------------------------
# Prompt = 可组合的片段模板
#   不再把 system prompt 写成一整段固定字符串，而是先拆成多个"可组合的片段"，
#   再根据运行时上下文决定当前应当拼接哪些片段。
#   get_system_prompt() 带进程内缓存，同一个 context 不重复拼接。
# ------------------------------------

PROMPT_SECTIONS = {
    "identity": (
        "You are a coding agent. "
        "Act directly on the task, keep answers concise, and prefer execution over explanation.\n"
        "Relevant memories are injected below. Respect user preferences from memory.\n"
        "When the user says 'remember' or expresses a clear preference, extract it as a memory."
    ),

    "workspace": f"Working directory: {WORKDIR}",

    "skills": "Skills available:\n{skills_catalog}",

    "multi_agent": (
        "===== Multi-Agent Protocol =====\n"
        "- Teammate lifecycle: spawn → submit_plan → review_plan → request_shutdown\n"
        "- When a teammate submits a plan, it appears in your inbox with a request_id (e.g., req_490151).\n"
        "- You MUST use review_plan(request_id, approve=True/False) to respond. Do NOT use send_message for approval.\n"
        "- When done, call request_shutdown(teammate_name) to cleanly stop the teammate.\n"
        "- Inbox is checked each round automatically — do NOT poll check_inbox repeatedly."
    ),

    "tools": "Enabled tools: {enabled_tools}",

    "memory": "Relevant memories:\n{memories}",
}


def update_context(context: dict | None = None, messages: list | None = None) -> dict:
    """根据当前运行环境，收集构建 system prompt 所需的所有上下文变量。"""
    context = dict(context or {})  # 复制一份，避免修改调用方传入的 dict

    return {
        "workspace": str(WORKDIR),
        "skills_catalog": list_skills(),
        "memories": read_memory_index(),
        "enabled_tools": context.get("enabled_tools", [t["name"] for t in TOOLS]),
    }


def assemble_system_prompt(context: dict) -> str:
    """根据 context 选择并拼接最终的 system prompt。"""
    sections = []

    # 恒定 section：身份、工作目录、多 agent 协议、skill 摘要
    sections.append(PROMPT_SECTIONS["identity"])
    sections.append(PROMPT_SECTIONS["workspace"])
    sections.append(PROMPT_SECTIONS["multi_agent"])

    skills_catalog = context.get("skills_catalog", "")
    if skills_catalog:
        sections.append(
            PROMPT_SECTIONS["skills"].format(skills_catalog=skills_catalog)
        )

    # 可选 section：只有 context 明确给出了工具列表时才追加
    enabled_tools = context.get("enabled_tools", [])
    if enabled_tools:
        sections.append(
            PROMPT_SECTIONS["tools"].format(
                enabled_tools=", ".join(enabled_tools)
            )
        )

    # 可选 section：只有 memory 索引非空时才追加，避免注入无意义的空块
    memories = context.get("memories", "")
    if memories:
        sections.append(PROMPT_SECTIONS["memory"].format(memories=memories))

    # 用两个换行连接各片段，保持可读性
    return "\n\n".join(sections)


# ---------------------------------------------------------------------------
# 进程内缓存：
#   用 context 的稳定序列化结果作为 cache key，当 context 没变化时直接复用
#   上次组装好的 prompt，避免同一轮任务里反复拼接完全相同的字符串。
#   不依赖 Python 内建 hash（跨进程不稳定），改用 json.dumps 生成稳定 key。
# ---------------------------------------------------------------------------

_last_context_key = None  # 上一次的 context 序列化 key
_last_prompt = None       # 上一次组装好的 prompt 结果


def get_system_prompt(context: dict) -> str:
    """带缓存的 prompt 获取函数。

    只要 context 内容一致（key/value 相同，顺序无关），就视为同一个 prompt，
    直接返回缓存结果，不重复调用 assemble_system_prompt。
    """
    global _last_context_key, _last_prompt

    # 生成稳定的缓存 key：将 context 序列化为 JSON 字符串
    key = json.dumps(context, sort_keys=True, ensure_ascii=False, default=str)

    # 缓存命中：key 没变，直接返回上次的 prompt
    if key == _last_context_key and _last_prompt is not None:
        return _last_prompt

    # 缓存未命中：重新组装并记录
    _last_context_key = key
    _last_prompt = assemble_system_prompt(context)
    return _last_prompt
