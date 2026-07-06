"""/audit 命令 — 查阅审计日志。"""


def run() -> str:
    from audit.logger import get_audit_entries

    entries = get_audit_entries(20)
    if not entries:
        return "暂无审计记录"
    lines = [f"[{e['time']}] {e['tool']:20s} | {e['status']}" for e in entries]
    return "\n".join(lines)
