# Prompt System Refactor Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Refactor flat prompt system to PromptBuilder + Section Registry architecture, integrate SkillRouter, maintain backward compatibility. All prompt text in English.

**Architecture:** PromptBuilder manages section registry (sorted by priority), each section is a standalone `build(builder, query, **kwargs) -> str` function. Skills section calls SkillRouter.route() via `skill_provider` callback, injecting top-5. Old `get_system_prompt()` wraps PromptBuilder internally, signature unchanged.

**Tech Stack:** Python dataclasses, no external dependencies

---

### Task 1: Create prompt/builder.py — PromptBuilder core

**Files:**
- Create: `E:\project\agent\miracle\prompt\builder.py`

- [ ] **Step 1: Write PromptBuilder + Section dataclass**

```python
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
```

- [ ] **Step 2: Verify import**

```bash
cd E:\project\agent\miracle && python -c "from prompt.builder import PromptBuilder, Section; print('OK')"
```

- [ ] **Step 3: Commit**

```bash
git add prompt/builder.py
git commit -m "feat: add PromptBuilder with Section Registry"
```

---

### Task 2: Create prompt/sections/ — all section files (English)

**Files:**
- Create: `E:\project\agent\miracle\prompt\sections\__init__.py`
- Create: `E:\project\agent\miracle\prompt\sections\identity.py`
- Create: `E:\project\agent\miracle\prompt\sections\tools.py`
- Create: `E:\project\agent\miracle\prompt\sections\workspace.py`
- Create: `E:\project\agent\miracle\prompt\sections\memory.py`
- Create: `E:\project\agent\miracle\prompt\sections\knowledge.py`
- Create: `E:\project\agent\miracle\prompt\sections\multi_agent.py`
- Create: `E:\project\agent\miracle\prompt\sections\task.py`
- Create: `E:\project\agent\miracle\prompt\sections\runtime.py`

- [ ] **Step 1: Create sections/__init__.py**

```python
"""Prompt sections — each file exposes build(builder, query, **kwargs) -> str."""
```

- [ ] **Step 2: Create sections/identity.py**

```python
"""Identity section."""

def build(builder, query=None, **_kw) -> str:
    return (
        "You are a coding agent. "
        "Act directly on the task, keep answers concise, "
        "and prefer execution over explanation.\n"
        "Relevant memories are injected below. "
        "Respect user preferences from memory.\n"
        "When the user says 'remember' or expresses a clear preference, "
        "extract it as a memory."
    )
```

- [ ] **Step 3: Create sections/tools.py** (reads name+desc from tool objects)

```python
"""Tooling section — reads name + description from tool objects."""

from config import TOOLS


def build(builder, query=None, **_kw) -> str:
    tools = builder._providers.get("tools", TOOLS)
    if not tools:
        return ""

    lines = ["## Tooling", "", "Available tools:"]
    for t in tools:
        name = getattr(t, "name", str(t))
        desc = getattr(t, "description", "") or ""
        if desc:
            desc = desc.split("\n")[0][:80]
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
```

- [ ] **Step 4: Create sections/workspace.py**

```python
"""Workspace section."""

from config import WORKDIR


def build(builder, query=None, **_kw) -> str:
    return (
        f"## Workspace\n\n"
        f"Working directory: `{WORKDIR}`\n\n"
        f"Path rules: relative paths are relative to `{WORKDIR}`. "
        f"Use absolute paths for directories outside the workspace."
    )
```

- [ ] **Step 5: Create sections/memory.py**

```python
"""Memory section."""

from memory import read_memory_index


def build(builder, query=None, **_kw) -> str:
    memories = read_memory_index()
    if not memories:
        return ""

    return (
        f"## Memory\n\n"
        f"Relevant long-term memories:\n\n"
        f"{memories}\n\n"
        f"Use memories naturally, as if you already knew them."
    )
```

- [ ] **Step 6: Create sections/knowledge.py**

```python
"""Knowledge section — reserved placeholder."""


def build(builder, query=None, **_kw) -> str:
    return ""  # future knowledge base integration
```

- [ ] **Step 7: Create sections/multi_agent.py**

```python
"""Multi-agent protocol section."""


def build(builder, query=None, **_kw) -> str:
    return (
        "## Multi-Agent Protocol\n\n"
        "Each communication tool is tagged [protocol] or [informal]:\n"
        "- [protocol] tools implement structured agent-to-agent workflows "
        "(request-response, approval gates). "
        "Prefer them for coordination, delegation, or lifecycle management.\n"
        "- [informal] tools are for unstructured chat. "
        "Do not use them when a matching [protocol] tool exists.\n"
        "- When you receive a protocol message, reply with the matching [protocol] tool.\n"
        "- Never send a request to yourself. The recipient must be a different teammate."
    )
```

- [ ] **Step 8: Create sections/task.py**

```python
"""Task lifecycle section."""


def build(builder, query=None, **_kw) -> str:
    return (
        "## Task Lifecycle\n\n"
        "When you claim a task from the board:\n"
        "1. Work on it using available tools\n"
        "2. When done, call complete_task(task_id) to mark it completed\n"
        "3. Do NOT loop or idle after finishing — submit and complete immediately"
    )
```

- [ ] **Step 9: Create sections/runtime.py**

```python
"""Runtime info section."""

from datetime import datetime


def build(builder, query=None, **_kw) -> str:
    now = datetime.now()
    model = builder._providers.get("model", "unknown")
    return (
        f"## Runtime\n\n"
        f"Current time: {now.strftime('%Y-%m-%d %H:%M:%S')} ({now.strftime('%A')})\n"
        f"Model: {model}"
    )
```

- [ ] **Step 10: Verify all sections import**

```bash
cd E:\project\agent\miracle && python -c "
from prompt.sections import identity, tools, workspace, memory, knowledge, multi_agent, task, runtime
print('OK')
"
```

- [ ] **Step 11: Commit**

```bash
git add prompt/sections/
git commit -m "feat: add 8 prompt sections migrated from existing builders (all English)"
```

---

### Task 3: Create skills section — SkillRouter integration

**Files:**
- Create: `E:\project\agent\miracle\prompt\sections\skills.py`

- [ ] **Step 1: Write Skills section**

```python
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
```

- [ ] **Step 2: Verify import**

```bash
cd E:\project\agent\miracle && python -c "from prompt.sections.skills import build; print('OK')"
```

- [ ] **Step 3: Commit**

```bash
git add prompt/sections/skills.py
git commit -m "feat: add skills section with SkillRouter ranked injection and fallback"
```

---

### Task 4: Update prompt/prompt.py — backward-compatible wrapper

**Files:**
- Modify: `E:\project\agent\miracle\prompt\prompt.py`

- [ ] **Step 1: Rewrite prompt.py, preserving old interface signatures**

```python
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
```

- [ ] **Step 2: Verify import + build**

```bash
cd E:\project\agent\miracle && python -c "
from prompt.prompt import get_builder, get_system_prompt, update_context
ctx = update_context({})
prompt = get_system_prompt(ctx)
print(f'Prompt length: {len(prompt)} chars')
print('OK')
"
```

- [ ] **Step 3: Commit**

```bash
git add prompt/prompt.py
git commit -m "refactor: migrate prompt system to PromptBuilder with backward-compatible wrapper"
```

---

### Task 5: Update main.py — inject SkillRouter

**Files:**
- Modify: `E:\project\agent\miracle\main.py`

- [ ] **Step 1: Add SkillRouter init and injection into main.py**

Add to imports:

```python
from config import BUILTIN_SKILLS_DIR, SKILLS_INDEX_DIR, EMBED_MODEL_PATH, RERANK_MODEL_PATH, EMBED_BACKEND, RERANK_BACKEND
from prompt.prompt import get_builder
from model.embedders import RemoteEmbedder
from model.rerankers import RemoteReranker
from skills.skill_encoder import LocalEmbedder
from skills.skill_reranker import LocalReranker
from skills.skill_router import SkillRouter
```

Add before the `while True` loop in `agent_loop`:

```python
# Initialize SkillRouter and inject into PromptBuilder (once)
_skill_router_initialized = False
if not _skill_router_initialized:
    if EMBED_BACKEND == "remote":
        from config import EMBED_API_URL, EMBED_API_KEY, EMBED_MODEL_NAME, EMBED_API_FORMAT
        embedder = RemoteEmbedder(EMBED_API_URL, EMBED_API_KEY, EMBED_MODEL_NAME, api_format=EMBED_API_FORMAT)
    else:
        embedder = LocalEmbedder(str(EMBED_MODEL_PATH))

    if RERANK_BACKEND == "remote":
        from config import RERANK_API_URL, RERANK_API_KEY, RERANK_MODEL_NAME
        reranker = RemoteReranker(RERANK_API_URL, RERANK_API_KEY, RERANK_MODEL_NAME)
    elif RERANK_BACKEND == "llm":
        from config import client, MODEL
        def llm_call(prompt):
            resp = client.messages.create(model=MODEL, max_tokens=1024,
                                          messages=[{"role": "user", "content": prompt}])
            return resp.content[0].text
        from model.rerankers import LLMReranker
        reranker = LLMReranker(llm_call)
    else:
        reranker = LocalReranker(str(RERANK_MODEL_PATH))

    router = SkillRouter(
        embedder=embedder, reranker=reranker,
        builtin_dir=str(BUILTIN_SKILLS_DIR), index_dir=str(SKILLS_INDEX_DIR),
    )
    router.startup()

    builder = get_builder()
    builder.set_skill_provider(router.route)
    builder.set_skill_map(router._skill_map)

    _skill_router_initialized = True
```

- [ ] **Step 2: Verify import**

```bash
cd E:\project\agent\miracle && python -c "import main; print('import OK')"
```

- [ ] **Step 3: Commit**

```bash
git add main.py
git commit -m "feat: wire SkillRouter into main.py and inject to PromptBuilder"
```

---

### Task 6: Test

**Files:**
- Modify: `E:\project\agent\miracle\prompt\__init__.py`

- [ ] **Step 1: Update prompt/__init__.py exports**

```python
from .prompt import get_system_prompt, update_context, get_builder
from .builder import PromptBuilder, Section

__all__ = [
    'get_system_prompt',
    'update_context',
    'get_builder',
    'PromptBuilder',
    'Section',
]
```

- [ ] **Step 2: End-to-end test — prompt build (no SkillRouter)**

```bash
cd E:\project\agent\miracle && python -c "
from prompt.prompt import get_system_prompt, update_context
ctx = update_context({'query': 'review this code for bugs'})
prompt = get_system_prompt(ctx)
print('=== Prompt ===')
print(prompt[:1000])
print('...')
print(f'Total: {len(prompt)} chars')
"
```

- [ ] **Step 3: End-to-end test — with SkillRouter (requires model)**

```bash
cd E:\project\agent\miracle && python skills_test.py
```

- [ ] **Step 4: Commit**

```bash
git add prompt/__init__.py
git commit -m "test: add prompt system integration tests"
```
