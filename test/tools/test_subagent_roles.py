"""Tests for SubAgent role presets."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent))

from subagents.roles import ROLE_PRESETS, get_role_preset, list_roles


class TestRolePresets:
    def test_four_roles_defined(self):
        assert len(ROLE_PRESETS) == 4
        for name in ("analyst", "planner", "executor", "reviewer"):
            assert name in ROLE_PRESETS

    def test_get_role_preset_returns_copy(self):
        a = get_role_preset("analyst")
        b = get_role_preset("analyst")
        assert a is not b  # 深拷贝，不是同一对象
        assert a == b       # 值相等

    def test_get_role_preset_unknown_returns_none(self):
        assert get_role_preset("nonexistent") is None

    def test_list_roles_count(self):
        roles = list_roles()
        assert len(roles) == 4
        for r in roles:
            assert "name" in r
            assert "description" in r
            assert "tools" in r
            assert "max_risk" in r


class TestSubAgentSpecWithRole:
    def test_role_auto_fills_tools(self):
        from subagents.spec import SubAgentSpec
        s = SubAgentSpec(name="test", description="desc", role="analyst")
        assert s.tools == ["grep", "glob", "read_file"]
        assert "分析专家" in s.system_prompt

    def test_role_auto_fills_max_risk(self):
        from subagents.spec import SubAgentSpec
        s = SubAgentSpec(name="test", description="desc", role="executor")
        assert s.max_risk == 2

    def test_role_respects_override(self):
        from subagents.spec import SubAgentSpec
        s = SubAgentSpec(
            name="test", description="desc", role="analyst",
            max_risk=3, tools=["custom"],
        )
        assert s.max_risk == 3
        assert s.tools == ["custom"]

    def test_no_role_preserves_manual(self):
        from subagents.spec import SubAgentSpec
        s = SubAgentSpec(
            name="test", description="desc",
            system_prompt="hello", tools=["x"], max_risk=2,
        )
        assert s.tools == ["x"]
        assert s.system_prompt == "hello"

    def test_unknown_role_raises(self):
        from subagents.spec import SubAgentSpec
        import pytest
        with pytest.raises(ValueError, match="Unknown role"):
            SubAgentSpec(name="test", description="desc", role="invalid")
