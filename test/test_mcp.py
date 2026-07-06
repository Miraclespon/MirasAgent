"""Integration tests for MCP client, wrapper, and registry."""

from unittest.mock import MagicMock, patch
import json as _json

from tools.mcp.types import McpToolDef
from tools.mcp.wrapper import McpToolWrapper, _infer_risk, _build_args_model
from tools.mcp.registry import normalize_mcp_name, McpToolRegistry
from tools.mcp.client import McpClient


class TestNormalizeMcpName:
    def test_alphanumeric_passes_through(self):
        assert normalize_mcp_name("github") == "github"

    def test_special_chars_replaced(self):
        assert normalize_mcp_name("my-server!") == "my-server_"

    def test_underscore_passes_through(self):
        assert normalize_mcp_name("my_server") == "my_server"


class TestInferRisk:
    def test_read_tool_is_risk_1(self):
        td = McpToolDef(name="search_docs", description="search documentation")
        assert _infer_risk(td) == 1

    def test_write_tool_is_risk_3(self):
        td = McpToolDef(name="create_issue", description="create a GitHub issue")
        assert _infer_risk(td) == 3

    def test_delete_tool_is_risk_4(self):
        td = McpToolDef(name="drop_table", description="drop a database table")
        assert _infer_risk(td) == 4

    def test_default_is_risk_2(self):
        td = McpToolDef(name="unknown_action", description="does something")
        assert _infer_risk(td) == 2


class TestBuildArgsModel:
    def test_build_model_from_schema(self):
        schema = {
            "properties": {
                "query": {"type": "string", "description": "search query"},
                "limit": {"type": "integer"},
            },
            "required": ["query"],
        }
        model = _build_args_model(schema)
        fields = model.model_fields
        assert "query" in fields
        assert "limit" in fields

    def test_empty_schema(self):
        model = _build_args_model({})
        assert model is not None


class TestMcpToolWrapper:
    def test_wrapper_execute_proxies_to_client(self):
        mock_client = MagicMock()
        mock_client.call_tool.return_value = "result from mcp"

        td = McpToolDef(
            name="search", description="search docs",
            input_schema={"properties": {"q": {"type": "string"}}, "required": ["q"]},
            server_name="docs", normalized_name="mcp__docs__search",
        )
        wrapper = McpToolWrapper(td, mock_client)

        result = wrapper.execute(q="test")
        assert result.status == "success"
        mock_client.call_tool.assert_called_once_with("search", {"q": "test"})


class TestMcpRegistry:
    def test_disconnect_nonexistent(self):
        registry = McpToolRegistry()
        try:
            registry.disconnect("nonexistent")
            assert False, "should have raised KeyError"
        except KeyError:
            pass

    def test_server_names_empty_initially(self):
        registry = McpToolRegistry()
        assert registry.server_names == []

    def test_get_tool_nonexistent(self):
        registry = McpToolRegistry()
        assert registry.get_tool("mcp__nonexistent__tool") is None
