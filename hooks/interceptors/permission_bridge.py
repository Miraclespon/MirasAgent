"""权限检查拦截器 — 风险等级 + 角色决策管线。"""

from hooks.event import Event
from hooks.registry import HookRegistry
from permission.rules import resolve_risk
from permission.roles import get_role_config


def _ask_user(tool_name: str, args: dict, reason: str) -> bool:
    """弹框询问用户是否允许。返回 True=允许, False=拒绝。"""
    print(f"\n[!] {reason}")

    # resolve_event 特殊处理：显示子智能体被阻止的原始调用
    if tool_name == "resolve_event":
        event_id = args.get("event_id", "")
        try:
            from subagents.event_bus import get_bus
            bus = get_bus()
            if bus.pending_count > 0:
                # 直接访问 _pending 查找原始工具信息
                state = bus._pending.get(event_id)
                if state:
                    print(f"   \033[91m[sub:{state.spec_name}]\033[0m wants: "
                          f"{state.pending_block_tool}({str(state.pending_block_args)[:120]})")
        except Exception:
            pass

    params_preview = {k: str(v)[:80] for k, v in args.items()}
    print(f"   Tool: {tool_name}({params_preview})")
    choice = input("   Allow? [y/N] ").strip().lower()
    return choice in ("y", "yes")


def permission_hook(**kwargs) -> str | None:
    """
    PRE_TOOL_USE 拦截器回调。
    1. 计算最终风险等级
    2. 与角色配置对比
    3. 放行 / 确认 / 拒绝
    返回 None=放行, str=阻断原因。
    """
    block = kwargs.get("block")
    if block is None:
        return None

    # 获取工具的 risk_level；如果工具未注册或未声明，默认 L4
    tool_name = block.name
    base_level = 4
    try:
        from tools import TOOL_HANDLERS
        tool = TOOL_HANDLERS.get(tool_name)
        if tool is not None:
            base_level = getattr(tool, "risk_level", 4)
    except Exception:
        pass

    args = getattr(block, "input", {}) or {}

    final_risk = resolve_risk(tool_name, base_level, args)
    role_cfg = get_role_config()
    max_risk = role_cfg["max_risk"]
    auto_approve = role_cfg["auto_approve"]

    # L4 + 无回滚方案 → 无论角色一律拒绝
    checkpointable = getattr(tool, "checkpointable", False) if tool is not None else False
    if final_risk >= 4 and not checkpointable:
        return (f"Permission denied: {tool_name} risk L4 and not checkpointable. "
                f"L4 tools must support rollback.")

    # 超出 max_risk → 拒绝
    if final_risk > max_risk:
        return (f"Permission denied: {tool_name} has final risk {final_risk}, "
                f"but current role allows up to {max_risk}")

    # 在 auto_approve 以下 → 静默放行
    if final_risk <= auto_approve:
        return None

    # 需要用户确认
    reason = f"Risk L{final_risk} > auto_approve L{auto_approve}. Need confirmation."
    if not _ask_user(tool_name, args, reason):
        return f"Permission denied by user: {tool_name}"

    return None


def register(reg: HookRegistry):
    reg.add_interceptor(Event.PRE_TOOL_USE, permission_hook, priority=100)
