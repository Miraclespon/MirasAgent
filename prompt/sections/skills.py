"""Skills section — SkillRouter integration."""

from common.log import logger


def build(builder, query=None, **_kw) -> str:
    provider = builder._skill_provider

    if query and provider:
        return _build_ranked(builder, query)
    else:
        return _build_full_list(builder)


def _build_ranked(builder, query: str) -> str:
    """With query: call SkillRouter, inject top-5 ranked results."""
    provider = builder._skill_provider
    try:
        result = provider(query)
    except Exception as e:
        logger.warning(f"[skills] SkillRouter call failed: {e}")
        return _build_full_list(builder)

    if not result or not result.candidates:
        return ""

    lines = [
        "## Skills",
        "",
        "Skills ranked by relevance to the current task (SkillRouter):",
        "",
    ]

    for i, c in enumerate(result.candidates):
        lines.append(f"{i+1}. **{c.name}** ({c.score:.2f})")
        desc = c.metadata.get("description", "")
        if desc:
            lines.append(f"   {desc[:150]}")
        lines.append("")

    lines.extend([
        "The top match is the most likely relevant skill.",
        "To use a skill: read its SKILL.md first, then strictly follow its instructions.",
        "If no skill clearly matches, use the general tools directly.",
        "",
    ])
    return "\n".join(lines)


def _build_full_list(builder) -> str:
    """No query: fallback to full skill list."""
    skill_map = builder._skill_map
    if not skill_map:
        return ""

    lines = [
        "## Skills",
        "",
        "Available skills:",
        "",
    ]

    for name, entry in skill_map.items():
        skill = entry.skill
        desc = (skill.description or "")[:80]
        lines.append(f"- **{name}**: {desc}")

    lines.append("")
    return "\n".join(lines)
