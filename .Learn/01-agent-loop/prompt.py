import json

from skills import list_skills
from config import *


# 1. 不再把 system prompt 写成一整段固定字符串
# 2. 而是先拆成多个“可组合的片段”
# 3. 再根据运行时上下文决定当前应当拼接哪些片段


PROMPT_SECTIONS = {
    "identity": (
        "You are a coding agent. "
        "Act directly on the task, keep answers concise, and prefer execution over explanation."
    ),

    "workspace": f"Working directory: {WORKDIR}",

    "skills": (
        f"Skills available:\n{SKILLS_DIR}\n"
        "Use load_skill to get full details when needed."
    ),

    "tools": f"Enabled tools: {enabled_tools}",

    "memory": "Relevant memories:\n{memories}",
}


def _load_memory_index() -> str:
    """读取 memory 索引文件内容。

    这里读取的是 `.memory/MEMORY.md`，它通常只保存一份轻量索引，
    适合放进 system prompt。若文件不存在或内容为空，则返回空字符串。
    """
    if not MEMORY_INDEX.exists():
        return ""
    content = MEMORY_INDEX.read_text(encoding="utf-8").strip()
    return content if content else ""


def update_context(context: dict | None = None, messages: list | None = None) -> dict:
    context = dict(context or {})
    return {
        "workspace": str(WORKDIR),
        "skills": list_skills(),
        "memories": _load_memory_index(),
        "enabled_tools": context.get("enabled_tools", []),
    }


def assemble_system_prompt(context: dict) -> str:
    """
    根据 context 选择并拼接最终的 system prompt。
    """
    sections = []

    # 1. 恒定 section：身份、工作目录、skills 摘要
    sections.append(PROMPT_SECTIONS["identity"])
    sections.append(PROMPT_SECTIONS["workspace"])
    sections.append(
        PROMPT_SECTIONS["skills"].format(
            skills_catalog=context.get("skills_catalog", "")
        )
    )

    # 2. 可选 section：只有 context 明确给出 enabled_tools 时才展示
    enabled_tools = context.get("enabled_tools", [])
    if enabled_tools:
        sections.append(
            PROMPT_SECTIONS["tools"].format(
                enabled_tools=", ".join(enabled_tools)
            )
        )

    # 3. 可选 section：只有 memory 索引真实存在且有内容时才注入
    memories = context.get("memories", "")
    if memories:
        sections.append(PROMPT_SECTIONS["memory"].format(memories=memories))

    return "\n\n".join(sections)

# - 使用 context 的稳定序列化结果作为 cache key
# - 当 context 没变化时，直接复用上次组装好的 prompt
# 这样做是“进程内缓存”，目的是避免同一轮任务里反复拼接完全相同的字符串。

_last_context_key = None
_last_prompt = None


def get_system_prompt(context: dict) -> str:
    """带缓存的 prompt 获取函数。

    为什么不用 Python 内建 hash：
    - hash 在不同进程之间不稳定
    - 嵌套 dict/list 的比较也不适合直接依赖 hash

    所以这里使用 `json.dumps(..., sort_keys=True)` 生成稳定 key，
    只要 context 内容一致，就视为同一个 prompt。
    """
    global _last_context_key, _last_prompt

    key = json.dumps(context, sort_keys=True, ensure_ascii=False, default=str)
    if key == _last_context_key and _last_prompt is not None:
        return _last_prompt

    _last_context_key = key
    _last_prompt = assemble_system_prompt(context)
    return _last_prompt
