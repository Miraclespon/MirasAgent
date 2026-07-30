"""权限检查拦截器 — 风险等级 + 角色决策管线。"""

from hooks.base import BaseHook,HookType
from hooks.event import Event


class PermissionHook(BaseHook):
    """PRE_TOOL_USE 拦截器：计算风险等级，与角色配置比对，决定放行/确认/拒绝。"""

    hook_type = HookType.INTERCEPTOR
    priority = 100

    def events(self):
        return {Event.PRE_TOOL_USE: self.handle}

    def handle(self, **kwargs) -> str | None:
        """主入口。返回 None=放行, str=阻断原因。"""
        block = kwargs.get("block")
        if block is None:
            return None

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

        # 计算风险等级
        from permission.rules import resolve_risk
        final_risk = resolve_risk(tool_name, base_level, args)
        # 获取用户角色配置
        from permission.roles import get_role_config
        role_cfg = get_role_config()
        # 获取角色相关配置
        max_risk = role_cfg["max_risk"]
        auto_approve = role_cfg["auto_approve"]

        # 1. L4 + checkpointable 不能回滚 -> 直接拒绝
        checkpointable = getattr(tool, "checkpointable", False) if tool is not None else False
        if final_risk >= 4 and not checkpointable:
            return (f"Permission denied: {tool_name} risk L4 and not checkpointable. "
                    f"L4 tools must support rollback.")
        # 2. 工具风险等级 > 角色可承受的最大等级 -> 直接拒绝
        if final_risk > max_risk:
            return (f"Permission denied: {tool_name} has final risk {final_risk}, "
                    f"but current role allows up to {max_risk}")

        # 3. 调用此工具的风险等级 <= 用户角色的auto_approve -> 直接放行
        if final_risk <= auto_approve:
            return None

        # 4. 弹窗询问用户——HITL
        reason = f"Risk L{final_risk} > auto_approve L{auto_approve}. Need confirmation."
        if not self._ask_user(tool_name, args, reason):
            return f"Permission denied by user: {tool_name}"

        return None

    def _ask_user(self, tool_name: str, args: dict, reason: str) -> bool:
        """弹框询问用户是否允许。"""
        print(f"\n[!] {reason}")

        if tool_name == "resolve_event":
            event_id = args.get("event_id", "")
            try:
                from subagents.event_bus import get_bus
                bus = get_bus()
                if bus.pending_count > 0:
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
