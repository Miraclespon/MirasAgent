"""
用于从技能生成提示语的技能格式化器。
"""

from typing import Dict, List
from skills.types import Skill, SkillEntry


def format_skills_for_prompt(skills: List[Skill]) -> str:
    """
    将技能格式化为系统提示语的一部分。

    遵循 Agent Skills 标准使用 XML 格式。
    排除设置了 disable_model_invocation=True 的技能。

    :param skills: 要格式化的技能列表
    :return: 格式化后的提示文本
    """
    # 过滤掉不应由模型调用的技能
    visible_skills = [s for s in skills if not s.disable_model_invocation]

    if not visible_skills:
        return ""

    lines = [
        "",
        "<available_skills>",
    ]

    for skill in visible_skills:
        lines.append("  <skill>")
        lines.append(f"    <name>{_escape_xml(skill.name)}</name>")
        lines.append(f"    <description>{_escape_xml(skill.description)}</description>")
        lines.append(f"    <location>{_escape_xml(skill.file_path)}</location>")
        lines.append(f"    <base_dir>{_escape_xml(skill.base_dir)}</base_dir>")
        lines.append("  </skill>")

    lines.append("</available_skills>")

    return "\n".join(lines)


def format_skill_entries_for_prompt(entries: List[SkillEntry]) -> str:
    """
    将技能条目格式化为系统提示语的一部分。

    :param entries: 要格式化的技能条目列表
    :return: 格式化后的提示文本
    """
    skills = [entry.skill for entry in entries]
    return format_skills_for_prompt(skills)


def format_unavailable_skills_for_prompt(
    entries: List[SkillEntry],
    missing_map: Dict[str, Dict[str, List[str]]],
) -> str:
    """
    将不可用（依赖条件未满足）的技能格式化为简短设置提示，
    以便 AI 引导用户完成配置。

    :param entries: 不可用的技能条目列表
    :param missing_map: 技能名称到其缺失依赖条件的映射字典
    :return: 格式化后的提示文本
    """
    if not entries:
        return ""

    lines = [
        "",
        "<unavailable_skills>",
        "以下技能已安装但尚未就绪。",
        "在相关场景下引导用户完成设置。",
    ]

    for entry in entries:
        skill = entry.skill
        missing = missing_map.get(skill.name, {})

        missing_parts = []
        for key, values in missing.items():
            missing_parts.append(f"{key}: {', '.join(values)}")
        missing_str = "; ".join(missing_parts) if missing_parts else "unknown"

        setup_hint = _extract_setup_hint(skill)

        lines.append("  <skill>")
        lines.append(f"    <name>{_escape_xml(skill.name)}</name>")
        lines.append(f"    <description>{_escape_xml(skill.description)}</description>")
        lines.append(f"    <missing>{_escape_xml(missing_str)}</missing>")
        if setup_hint:
            lines.append(f"    <setup>{_escape_xml(setup_hint)}</setup>")
        lines.append("  </skill>")

    lines.append("</unavailable_skills>")
    return "\n".join(lines)


def _extract_setup_hint(skill: Skill) -> str:
    """
    从 SKILL.md 内容中提取设置部分作为简短提示。
    返回 ## Setup 部分的前几行。
    """
    content = skill.content
    if not content:
        return ""

    import re
    match = re.search(r'^##\s+Setup\s*\n(.*?)(?=\n##\s|\Z)', content, re.MULTILINE | re.DOTALL)
    if not match:
        return ""

    setup_text = match.group(1).strip()
    lines = setup_text.split('\n')
    hint_lines = [l.strip() for l in lines[:6] if l.strip()]
    return ' '.join(hint_lines)[:300]


def _escape_xml(text: str) -> str:
    """转义 XML 特殊字符。"""
    return (text
            .replace('&', '&amp;')
            .replace('<', '&lt;')
            .replace('>', '&gt;')
            .replace('"', '&quot;')
            .replace("'", '&apos;'))
