"""Anthropic Prompt Caching helpers. Offloads static content to server-side cache."""


def with_cache_system(system: str) -> list[dict]:
    """Wrap system prompt as a cached text block."""
    return [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]


def with_cache_tools(tools: list[dict]) -> list[dict]:
    """Add cache_control to the last tool definition."""
    if not tools:
        return tools
    result = list(tools)
    result[-1] = {**result[-1], "cache_control": {"type": "ephemeral"}}
    return result


def with_cache_messages(messages: list[dict], uncached_tail: int = 2) -> list[dict]:
    """Mark a cache breakpoint before the last N messages.

    Everything before the breakpoint is eligible for caching;
    the tail remains uncached since it changes every turn.
    """
    if len(messages) <= uncached_tail:
        return messages
    breakpoint_idx = len(messages) - uncached_tail
    msg = dict(messages[breakpoint_idx])
    content = msg.get("content", "")
    if isinstance(content, str):
        msg["content"] = [{"type": "text", "text": content,
                           "cache_control": {"type": "ephemeral"}}]
    elif isinstance(content, list) and content:
        msg["content"] = [b.model_dump() if hasattr(b, "model_dump") else b
                          for b in content]
        msg["content"][-1] = {**msg["content"][-1],
                              "cache_control": {"type": "ephemeral"}}
    result = list(messages)
    result[breakpoint_idx] = msg
    return result
