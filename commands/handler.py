"""命令分发器。"""


def handle(query: str, messages: list | None = None) -> str | None:
    """处理 CLI 命令。返回响应字符串表示已处理，返回 None 表示非命令。"""
    q = query.strip()

    if q == "/role":
        from commands.role import list_roles
        return list_roles()

    if q.startswith("/role "):
        from commands.role import switch
        return switch(q)

    if q == "/audit":
        from commands.audit import run
        return run()

    if q == "/compact":
        from commands.compact import run
        return run(messages or [])

    return None
