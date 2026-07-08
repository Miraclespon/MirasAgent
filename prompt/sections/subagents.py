"""Sub-agents section — 注入可用子智能体列表和角色预设到系统提示词。"""


def build(builder, query=None, **_kw) -> str:
    try:
        from subagents import get_registry
        from subagents.roles import list_roles
    except ImportError:
        return ""

    registry = get_registry()
    if registry is None:
        return ""

    from utils.utils import create_xml

    parts = []

    # 已注册的子智能体
    specs = registry.list_for_llm()
    if specs:
        lines = [f"{s['name']}: {s['description']}" for s in specs]
        parts.append(create_xml("available_subagents", lines=lines))

    # 可用角色预设
    roles = list_roles()
    if roles:
        role_lines = [
            f"{r['name']}: {r['description']} | tools=[{', '.join(r['tools'])}] | max_risk={r['max_risk']}"
            for r in roles
        ]
        parts.append(create_xml("available_subagent_roles", subagents=role_lines))

    if not parts:
        return ""

    parts.append(
        "To use a registered sub-agent: subagent(subagent_type=\"<name>\", description=\"...\"). "
        "To create with role preset: subagent(role=\"analyst\", name=\"...\", description=\"...\"). "
        "To create fully custom: subagent(name=\"...\", system_prompt=\"...\", description=\"...\")."
    )
    return "\n".join(parts)


