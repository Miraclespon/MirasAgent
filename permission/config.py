"""权限配置加载器 — 从 YAML 读取工具权限定义。

提供 get_tool_permission() 供拦截器和运行时查询，
并保持与旧式工具类字段 (getattr) 的向后兼容。
"""

from pathlib import Path
from typing import Any

import yaml

_CONFIG_PATH = Path(__file__).parent / "tool_permissions.yaml"
_CACHE: dict[str, dict[str, Any]] | None = None

# 默认值（对应 BaseTool 默认字段）
_DEFAULT_RISK_LEVEL = 4
_DEFAULT_CHECKPOINTABLE = False


def _load() -> dict[str, dict[str, Any]]:
    global _CACHE
    if _CACHE is not None:
        return _CACHE
    if not _CONFIG_PATH.exists():
        _CACHE = {}
        return _CACHE
    with open(_CONFIG_PATH, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}
    _CACHE = raw
    return _CACHE


def reload() -> None:
    """Clear cache and reload on next access."""
    global _CACHE
    _CACHE = None


def get_tool_permission(tool_name: str) -> dict[str, Any]:
    """Return full permission dict for a tool.

    Keys: risk_level, checkpointable
    Falls back to defaults if tool not in config.
    """
    config = _load()
    entry = config.get(tool_name, {})
    return {
        "risk_level": entry.get("risk_level", _DEFAULT_RISK_LEVEL),
        "checkpointable": entry.get("checkpointable", _DEFAULT_CHECKPOINTABLE),
    }


def get_risk_level(tool_name: str) -> int:
    """Get base risk level for a tool. Falls back to 4."""
    return get_tool_permission(tool_name)["risk_level"]


def get_checkpointable(tool_name: str) -> bool:
    """Get checkpointable flag for a tool. Falls back to False."""
    return get_tool_permission(tool_name)["checkpointable"]


def list_all_permissions() -> dict[str, dict[str, Any]]:
    """Return full permission config dict (for debugging/inspection)."""
    return dict(_load())
