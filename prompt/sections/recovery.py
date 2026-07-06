"""Recovery section — teaches agent to use rollback instead of manually rewriting."""


def build(builder, query=None, **_kw) -> str:
    return (
        "## File Recovery\n\n"
        "Every time you write or edit a file, the system saves a checkpoint "
        "of the old content before the change. "
        'When the user says "回滚", "撤销", "revert", or "undo that change":\n\n'
        "1. Call **rollback(file=\"path\")** to restore the file from its checkpoint.\n"
        "2. The checkpoint has the exact old content — do NOT try to rewrite "
        "the file from memory.\n"
        "3. If the user wants to undo all changes, use rollback(all=True).\n\n"
        "Rollback is always more reliable than manually rewriting, because "
        "the checkpoint holds the real previous content."
    )
