"""角色定义与会话级角色管理。"""

import threading

# ═══ 角色定义 ═══

ROLES = {
    "viewer":    {"max_risk": 1, "auto_approve": 1},
    "assistant": {"max_risk": 2, "auto_approve": 2},
    "developer": {"max_risk": 3, "auto_approve": 2},
    "admin":     {"max_risk": 4, "auto_approve": 3},
}

DEFAULT_ROLE = "developer"

# ═══ 会话级角色状态 ═══

_current_role: str = DEFAULT_ROLE
_role_lock = threading.Lock()


def current_role() -> str:
    """返回当前角色名。"""
    return _current_role


def switch_role(name: str) -> tuple[bool, str]:
    """切换角色。返回 (成功, 消息)。
    仅支持 ROLES 中已定义的角色名。
    """
    global _current_role
    name = name.strip().lower()
    if name not in ROLES:
        return False, f"未知角色: {name}。可用角色: {', '.join(ROLES)}"
    with _role_lock:
        _current_role = name
    return True, f"已切换为 {name}"


def role_label() -> str:
    """返回当前角色的人可读标签，用于 prompt 注入。"""
    r = current_role()
    cfg = ROLES[r]
    return f"{r} (max_risk={cfg['max_risk']}, auto_approve={cfg['auto_approve']})"


def get_role_config() -> dict:
    """返回当前角色的配置 dict。"""
    return ROLES[current_role()]
