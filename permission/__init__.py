"""权限管控模块 — 风险等级、升降级规则、角色管理、中央配置。"""

from permission.config import (
    get_tool_permission, get_risk_level, get_checkpointable,
    reload as reload_permissions, list_all_permissions,
)
from permission.rules import resolve_risk, RISK_RULES
from permission.roles import ROLES, current_role, switch_role, role_label, get_role_config
