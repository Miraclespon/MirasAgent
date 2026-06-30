import json

from skills.skills import list_skills
from memory import read_memory_index
from tools import TOOLS
from config import *


# ---------------------------------------------------------------------------
# Prompt builders
#   每个 prompt 片段是一个可独立调用的函数，方便扩展和复用。
#   新增片段只需加一个 builder 函数，在 assemble_system_prompt 中拼接即可。
#   同一套 builder 既可用于 Lead 也可用于 teammate（如 build_multi_agent_prompt）。
# ---------------------------------------------------------------------------

def build_identity_prompt() -> str:
    return (
        "You are a coding agent. "
        "Act directly on the task, keep answers concise, and prefer execution over explanation.\n"
        "Relevant memories are injected below. Respect user preferences from memory.\n"
        "When the user says 'remember' or expresses a clear preference, extract it as a memory."
    )


def build_workspace_prompt() -> str:
    return f"Working directory: {WORKDIR}"


def build_multi_agent_prompt() -> str:
    return (
        "===== Multi-Agent Protocol =====\n"
        "Each communication tool is tagged [protocol] or [informal]. Follow the tag's intent:\n"
        "- [protocol] tools implement structured agent-to-agent workflows "
        "(e.g., request-response, approval gates). "
        "Prefer [protocol] tools when the task involves coordination, delegation, or lifecycle management.\n"
        "- [informal] tools are for unstructured chat. "
        "Do not use them for any workflow that has a dedicated [protocol] tool.\n"
        "- When inbox delivers a protocol message, respond with the matching [protocol] tool, not a chat message.\n"
        "- Never send a request to yourself. The recipient must be a different teammate.\n"
        "\n"
    )

def build_task_prompt() -> str:
    return (
        "===== Task Lifecycle =====\n"
        "When you claim a task from the board:\n"
        "1. Work on it using available tools (write_file, bash, etc.).\n"
        "2. When done, call complete_task(task_id) to mark it completed — this unblocks downstream tasks.\n"
        "Do NOT loop or idle after finishing — submit and complete immediately."
    )


def build_skills_prompt(skills_catalog: str) -> str:
    return f"Skills available:\n{skills_catalog}"


def build_tools_prompt(enabled_tools: list) -> str:
    return f"Enabled tools: {', '.join(enabled_tools)}"


def build_memory_prompt(memories: str) -> str:
    return f"Relevant memories:\n{memories}"


# ---------------------------------------------------------------------------
# Assembly
# ---------------------------------------------------------------------------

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

    # 恒定 section：身份、工作目录、多 agent 协议
    sections.append(build_identity_prompt())
    sections.append(build_workspace_prompt())
    sections.append(build_multi_agent_prompt())

    # 可选 section：skill 摘要
    skills_catalog = context.get("skills_catalog", "")
    if skills_catalog:
        sections.append(build_skills_prompt(skills_catalog))

    # 可选 section：只有 context 明确给出了工具列表时才追加
    enabled_tools = context.get("enabled_tools", [])
    if enabled_tools:
        sections.append(build_tools_prompt(enabled_tools))

    # 可选 section：只有 memory 索引非空时才追加，避免注入无意义的空块
    memories = context.get("memories", "")
    if memories:
        sections.append(build_memory_prompt(memories))

    # 用两个换行连接各片段，保持可读性
    return "\n\n".join(sections)


# ---------------------------------------------------------------------------
# 进程内缓存：
#   用 context 的稳定序列化结果作为 cache key，当 context 没变化时直接复用
#   上次组装好的 prompt，避免同一轮任务里反复拼接完全相同的字符串。
#   不依赖 Python 内建 hash（跨进程不稳定），改用 json.dumps 生成稳定 key。
# ---------------------------------------------------------------------------

_last_context_key = None  # 上一次的 context 序列化 key
_last_prompt = None        # 上一次组装好的 prompt 结果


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
