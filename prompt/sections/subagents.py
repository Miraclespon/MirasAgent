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
    return create_xml("available_subagents", lines=lines)
