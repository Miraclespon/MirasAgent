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
