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
