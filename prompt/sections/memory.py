"""Memory section — uses vector retriever if available."""


def build(builder, query=None, messages=None, **_kw) -> str:
    retriever = builder.get_provider("memory_retriever")
    if not retriever or not messages:
        return ""

    injection = retriever.retrieve_for_system_prompt(messages)
    return injection or ""
