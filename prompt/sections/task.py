"""Task lifecycle section."""


def build(builder, query=None, **_kw) -> str:
    return (
        "## Task Lifecycle\n\n"
        "When you claim a task from the board:\n"
        "1. Work on it using available tools\n"
        "2. When done, call complete_task(task_id) to mark it completed\n"
        "3. Do NOT loop or idle after finishing — submit and complete immediately"
    )
