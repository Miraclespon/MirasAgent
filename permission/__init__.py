"""权限管控模块 — 风险等级、升降级规则、角色管理。"""

from permission.rules import resolve_risk, RISK_RULES

try:
    from permission.roles import ROLES, current_role, switch_role, role_label
except ImportError:
    pass
