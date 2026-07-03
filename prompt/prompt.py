"""
Prompt public API. Uses PromptBuilder + Section Registry internally.
"""

from prompt.builder import PromptBuilder

_builder: PromptBuilder | None = None


def _init_builder() -> PromptBuilder:
    """Create and configure the default PromptBuilder with all sections."""
    from config import MODEL
    try:
        from tools import TOOLS
    except ImportError:
        TOOLS = []
    from prompt.sections import (
        identity, tools, workspace, skills, memory,
        knowledge, multi_agent, task, runtime, recovery,
        subagents,
    )

    b = PromptBuilder()

    b.register("tools",       tools.build,       priority=10)
    b.register("workspace",   workspace.build,   priority=20)
    b.register("recovery",    recovery.build,    priority=25)
    b.register("subagents",   subagents.build,   priority=28)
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
    b.set_provider("memory_retriever", None)  # injected later by main

    return b


def get_builder() -> PromptBuilder:
    """Get the global PromptBuilder instance. Use this to inject SkillRouter etc."""
    global _builder
    if _builder is None:
        _builder = _init_builder()
    return _builder


# ── Legacy interface (signatures unchanged) ──

def set_memory_retriever(retriever):
    get_builder().set_provider("memory_retriever", retriever)


def get_system_prompt(query: str = "", messages: list | None = None) -> str:
    return get_builder().build(query=query, messages=messages)


