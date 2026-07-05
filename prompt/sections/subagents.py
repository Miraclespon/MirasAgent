"""Sub-agents section — 注入可用子智能体列表到系统提示词。"""


def build(builder, query=None, **_kw) -> str:
    try:
        from subagents import get_registry
    except ImportError:
        return ""

    registry = get_registry()
    if registry is None:
        return ""

    specs = registry.list_for_llm()
    if not specs:
        return ""

    from utils.utils import create_xml

    lines = [f"{s['name']}: {s['description']}" for s in specs]
    xml = create_xml("available_subagents", lines=lines)
    xml += (
        "\nTo delegate a task to a registered sub-agent above, "
        "use create_task(subagent_type=\"<name>\", subject=\"...\", description=\"...\"). "
        "The sub-agent pool will automatically claim and execute the task. "
        "Do NOT call the subagent tool for registered sub-agents. "
        "The subagent tool is ONLY for creating temporary one-off helpers "
        "(name + system_prompt)."
    )
    return xml
