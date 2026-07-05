"""Subagent system prompt builder — 复用 PromptBuilder 构建完整的子智能体提示词。"""

from __future__ import annotations


def build_subagent_system_prompt(spec, tool_schemas: list[dict]) -> str:
    """为子智能体构建完整系统提示词。

    包含: identity, tools, workspace, skills, memory, recovery, runtime
    排除: subagents, multi_agent, task, knowledge
    """
    from config import MODEL
    from prompt.builder import PromptBuilder
    from prompt.sections import (
        tools, workspace, skills, memory, runtime, recovery,
    )

    b = PromptBuilder()

    # ── 子智能体专属 sections ──
    b.register("tools",     tools.build,     priority=10)
    b.register("workspace", workspace.build, priority=20)
    b.register("recovery",  recovery.build,  priority=25)
    b.register("skills",    skills.build,    priority=30)
    b.register("memory",    memory.build,    priority=40)
    b.register("identity",  _identity_build, priority=90)
    b.register("runtime",   runtime.build,   priority=100)

    b.set_provider("tools", tool_schemas)
    b.set_provider("model", MODEL)
    b.set_provider("subagent_spec", spec)

    # 注入 memory retriever — 跟主智能体共享记忆
    try:
        from prompt import get_builder
        main_builder = get_builder()
        b.set_provider("memory_retriever", main_builder.get_provider("memory_retriever"))
    except Exception:
        pass

    return b.build()


def _identity_build(builder, query=None, **_kw) -> str:
    """子智能体身份描述。"""
    spec = builder.get_provider("subagent_spec")
    if spec is None:
        return ""

    model_name = builder.get_provider("model") or "unknown"

    return (
        f"## Identity\n\n"
        f"You are the **{spec.name}** sub-agent.\n"
        f"Role: {spec.system_prompt}\n\n"
        f"- Focus only on the task you were given. Do NOT delegate further.\n"
        f"- Use your available tools to complete the task, then return a concise summary of your findings.\n"
        f"- You are running on model: {model_name}.\n"
        f"- If you encounter permission issues, the main agent will resolve them for you.\n"
    )
