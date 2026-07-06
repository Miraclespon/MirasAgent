"""/role 命令 — 切换角色。"""


def list_roles() -> str:
    from permission.roles import ROLES, current_role, switch_role

    curr = current_role()
    names = list(ROLES.keys())
    lines = [f"当前角色: {curr}", "可用角色:"]
    for i, name in enumerate(names, 1):
        cfg = ROLES[name]
        marker = " ← 当前" if name == curr else ""
        lines.append(
            f"  [{i}] {name:12s}  max_risk={cfg['max_risk']}  "
            f"auto_approve={cfg['auto_approve']}{marker}"
        )
    print("\n".join(lines))

    try:
        choice = input(f"  选择 [1-{len(names)}]: ").strip()
        idx = int(choice) - 1
        if 0 <= idx < len(names):
            switch_role(names[idx])
            return f"[OK] 已切换为 {names[idx]}"
    except (ValueError, EOFError, KeyboardInterrupt):
        pass

    return "已取消"


def switch(q: str) -> str:
    from permission.roles import ROLES, switch_role

    name = q.split(" ", 1)[1].strip() if " " in q else ""
    if not name:
        return list_roles()

    ok, msg = switch_role(name)
    if not ok:
        available = ", ".join(ROLES)
        return f"[ERR] 输入错误！role 分为: {available}"
    return f"[OK] {msg}"
