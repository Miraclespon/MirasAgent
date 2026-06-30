from config import client, MODEL, WORKDIR

SUB_SYSTEM = (
    f"You are a coding agent at {WORKDIR}. "
    "Complete the task you were given, then return a concise summary. "
    "Do not delegate further."
)


def _extract_text(content) -> str:
    if isinstance(content, list):
        return "\n".join(b.text for b in content if getattr(b, "type", None) == "text")
    return str(content)


def run_subagent(description: str, tools: list, handlers: dict) -> str:
    """Launch a subagent for a complex subtask. Returns only the final conclusion."""
    messages = [{"role": "user", "content": description}]

    for _ in range(30):
        response = client.messages.create(
            model=MODEL, system=SUB_SYSTEM,
            messages=messages, tools=tools, max_tokens=8000,
        )
        messages.append({"role": "assistant", "content": response.content})

        if response.stop_reason != "tool_use":
            break

        results = []
        for block in response.content:
            if block.type == "tool_use":
                handler = handlers.get(block.name)
                if handler:
                    result = handler.execute(**block.input)
                    output = str(result.result)
                else:
                    output = f"Unknown: {block.name}"
                print(f"  \033[90m[sub] {block.name}: {str(output)[:100]}\033[0m")
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": output})
        messages.append({"role": "user", "content": results})

    for msg in reversed(messages):
        if msg["role"] == "assistant":
            text = _extract_text(msg["content"])
            if text:
                return text
    return "Subagent stopped without final answer."
