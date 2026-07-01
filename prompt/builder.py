"""
PromptBuilder — Section Registry based system prompt assembler.

Usage:
    builder = PromptBuilder()
    builder.register("tools", build_tools, priority=10)
    builder.set_skill_provider(skill_router.route)
    prompt = builder.build(query=user_query)
"""

from __future__ import annotations

from typing import Callable, Dict, List, Optional, Any
from dataclasses import dataclass, field

from common.log import logger


@dataclass
class Section:
    """A composable prompt section."""
    name: str
    builder: Callable[..., str]
    priority: int = 50


class PromptBuilder:
    """Manages section registration, ordering, and assembly."""

    def __init__(self):
        self._sections: List[Section] = []
        self._providers: Dict[str, Any] = {}
        self._skill_provider: Optional[Callable] = None
        self._skill_map: Dict[str, Any] = {}

    # ── Registration ──

    def register(self, name: str, builder: Callable[..., str],
                 priority: int = 50) -> None:
        """Register a prompt section. Lower priority = earlier in prompt."""
        self._sections.append(Section(name, builder, priority))
        logger.debug(f"[PromptBuilder] register section: {name} (prio={priority})")

    # ── Provider injection ──

    def set_skill_provider(self, provider: Callable) -> None:
        """Inject skill routing function: provider(query: str) -> RouteResult."""
        self._skill_provider = provider

    def set_skill_map(self, skill_map: Dict[str, Any]) -> None:
        """Inject skill map: {skill_id: SkillEntry}, used in fallback mode."""
        self._skill_map = skill_map

    def set_provider(self, name: str, provider: Any) -> None:
        """Inject other data sources: tools, memory, knowledge, etc."""
        self._providers[name] = provider

    def get_provider(self, name: str) -> Any:
        """Retrieve a previously injected provider. Returns None if not set."""
        return self._providers.get(name)

    # ── Build ──

    def build(self, query: Optional[str] = None, **kwargs) -> str:
        """Sort sections by priority, call each builder, join results."""
        sections = sorted(self._sections, key=lambda s: s.priority)

        parts = []
        for sec in sections:
            try:
                result = sec.builder(self, query=query, **kwargs)
                if result:
                    parts.append(result)
            except Exception as e:
                logger.warning(
                    f"[PromptBuilder] section '{sec.name}' failed: {e}"
                )
                continue

        prompt = "\n\n".join(parts)
        logger.debug(f"[PromptBuilder] built: {len(parts)} sections, {len(prompt)} chars")
        return prompt
