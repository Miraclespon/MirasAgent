"""
Prompt public API — update_context() and get_system_prompt() signatures unchanged.
Internally uses PromptBuilder + Section Registry.
"""

import json

from config import WORKDIR, MODEL
from tools import TOOLS
from skills.skills import list_skills
from memory import read_memory_index
from prompt.builder import PromptBuilder
from prompt.sections import (
    identity, tools, workspace, skills, memory,
    knowledge, multi_agent, task, runtime,
)


# ── Singleton builder ──

_builder: PromptBuilder | None = None


def _init_builder() -> PromptBuilder:
    """Create and configure the default PromptBuilder with all sections."""
    b = PromptBuilder()

    b.register("tools",       tools.build,       priority=10)
    b.register("workspace",   workspace.build,   priority=20)
    b.register("skills",      skills.build,      priority=30)
    b.register("memory",      memory.build,      priority=40)
    b.register("knowledge",   knowledge.build,   priority=50)
    b.register("multi_agent", multi_agent.build, priority=60)
    b.register("task",        task.build,        priority=65)
    b.register("identity",    identity.build,    priority=90)
    b.register("runtime",     runtime.build,     priority=100)

    # Inject default providers
    b.set_provider("tools", TOOLS)
    b.set_provider("model", MODEL)

    return b


def get_builder() -> PromptBuilder:
    """Get the global PromptBuilder instance. Use this to inject SkillRouter etc."""
    global _builder
    if _builder is None:
        _builder = _init_builder()
    return _builder


# ── Legacy interface (signatures unchanged) ──

def update_context(context: dict | None = None,
                   messages: list | None = None) -> dict:
    """Collect context variables for system prompt. Signature unchanged."""
    context = dict(context or {})

    return {
        "workspace": str(WORKDIR),
        "skills_catalog": list_skills(),
        "memories": read_memory_index(),
        "enabled_tools": context.get("enabled_tools",
                                     [t["name"] for t in TOOLS]),
        "query": context.get("query"),
    }


# ── Caching ──

_last_context_key: str | None = None
_last_prompt: str | None = None


def get_system_prompt(context: dict) -> str:
    """Cached prompt retrieval. Signature unchanged."""
    global _last_context_key, _last_prompt

    key = json.dumps(context, sort_keys=True, ensure_ascii=False,
                     default=str)

    if key == _last_context_key and _last_prompt is not None:
        return _last_prompt

    builder = get_builder()
    query = context.get("query")

    # Sync skill_map to builder (for fallback mode)
    builder.set_skill_map(context.get("_skill_map", {}))

    _last_context_key = key
    _last_prompt = builder.build(query=query)
    return _last_prompt
