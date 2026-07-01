"""Tooling section — reads name + description from tool objects."""


def build(builder, query=None, **_kw) -> str:
    try:
        from tools import TOOLS
    except ImportError:
        TOOLS = []
    tools = builder._providers.get("tools", TOOLS)
    if not tools:
        return ""

    lines = ["## Tooling", "", "Available tools:"]
    for t in tools:
        if isinstance(t, dict):
            name = t.get("name", str(t))
            desc = t.get("description", "") or ""
        else:
            name = getattr(t, "name", str(t))
            desc = getattr(t, "description", "") or ""
        if desc:
            desc = desc.split("\n")[0][:200]
        lines.append(f"- {name}: {desc}" if desc else f"- {name}")

    lines.extend([
        "",
        "Tool-calling style:",
        "- For multi-step tasks, briefly explain what you're doing and why",
        "- Keep going until the task is done, then report the result",
        "- Always redact secrets, tokens and other sensitive info",
        "",
    ])
    return "\n".join(lines)
