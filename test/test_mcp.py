"""Integration tests for MCP client, wrapper, and registry."""

from unittest.mock import MagicMock, patch, call
import json as _json

from tools.mcp.types import McpToolDef
from tools.mcp.wrapper import McpToolWrapper, _infer_risk, _build_args_model
from tools.mcp.registry import normalize_mcp_name, McpToolRegistry
from tools.mcp.client import McpClient
from tools.mcp.transport import StdioTransport


class TestMcpFullFlow:
    """完整的 Mock-subprocess 集成测试：连接 → 发现 → 调用 → 断开。"""

    def _make_mock_process(self, initial_responses: dict[str, dict]) -> MagicMock:
        """创建一个 mock subprocess.Popen 实例，根据 JSON-RPC method 返回固定响应。"""
        mock_proc = MagicMock()

        def side_effect_readline():
            # 从 stdin 最近写入的内容推断 method，返回对应响应
            return ""

        # 直接用缓存记录写入内容 → 返回对应的响应
        writes = []

        def side_effect_write(data: str):
            writes.append(data)
            req = _json.loads(data.strip())
            method = req.get("method", "")
            # 根据 method 返回对应的 mock 响应
            response = initial_responses.get(method, {"error": {"message": f"unknown method: {method}"}})
            response["jsonrpc"] = "2.0"
            response["id"] = req.get("id", "0")
            mock_proc.stdout.readline.return_value = _json.dumps(response) + "\n"

        mock_proc.stdin.write.side_effect = side_effect_write
        return mock_proc

    @patch("subprocess.Popen")
    def test_full_mcp_flow(self, mock_popen):
        """模拟一个完整的 MCP 对话：connect → tools/list → tools/call → disconnect。"""
        # ── 1. 准备好 mock server 的响应 ──
        server_responses = {
            "initialize": {
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "serverInfo": {"name": "test-server", "version": "1.0"},
                }
            },
            "tools/list": {
                "result": {
                    "tools": [
                        {
                            "name": "search",
                            "description": "search documentation",
                            "inputSchema": {
                                "type": "object",
                                "properties": {
                                    "q": {"type": "string", "description": "search query"},
                                    "limit": {"type": "integer", "description": "max results"},
                                },
                                "required": ["q"],
                            },
                        },
                        {
                            "name": "delete_all",
                            "description": "delete everything (destructive)",
                            "inputSchema": {
                                "type": "object",
                                "properties": {"confirm": {"type": "boolean"}},
                                "required": ["confirm"],
                            },
                        },
                    ]
                }
            },
            "tools/call": {
                "result": {
                    "content": [{"type": "text", "text": "Found 3 results:\n- doc1: MCP overview\n- doc2: transport spec\n- doc3: auth guide"}]
                }
            },
        }

        # 模拟子进程
        mock_proc = MagicMock()
        writes = []

        def on_write(data: str):
            writes.append(data)
            req = _json.loads(data.strip())
            method = req.get("method", "")
            resp = server_responses.get(method, {"error": {"message": "unknown"}})
            resp["jsonrpc"] = "2.0"
            resp["id"] = req.get("id", "0")
            mock_proc.stdout.readline.return_value = _json.dumps(resp) + "\n"

        mock_proc.stdin.write.side_effect = on_write
        mock_popen.return_value = mock_proc

        # ── 2. 创建 StdioTransport + 连接 ──
        transport = StdioTransport("python", ["-m", "mock_mcp_server"])
        client = McpClient("docs", transport)

        # ── 3. connect → tools/list ──
        tools = client.connect()
        assert len(tools) == 2, f"expected 2 tools, got {len(tools)}"
        assert tools[0].name == "search"
        assert tools[1].name == "delete_all"
        assert tools[0].normalized_name == "mcp__docs__search"
        assert tools[1].normalized_name == "mcp__docs__delete_all"

        # ── 4. 通过 McpToolRegistry 注册 ──
        registry = McpToolRegistry()
        registry._clients["docs"] = client
        for t in tools:
            wrapper = McpToolWrapper(t, client)
            registry._wrappers[wrapper.name] = wrapper

        # ── 5. 验证 wrapper schema ──
        wrapper = registry.get_tool("mcp__docs__search")
        assert wrapper is not None
        assert wrapper.name == "mcp__docs__search"
        assert wrapper.risk_level == 1  # "search" → read → risk 1
        assert "q" in wrapper.args_schema.model_fields
        assert wrapper.args_schema.model_fields["q"].is_required() is True

        wrapper2 = registry.get_tool("mcp__docs__delete_all")
        assert wrapper2 is not None
        assert wrapper2.risk_level == 4  # "delete" → destructive → risk 4

        # ── 6. 调用工具 ──
        result = wrapper.execute(q="MCP protocol")
        assert result.status == "success"
        assert "Found 3 results" in result.result
        assert "MCP overview" in result.result

        # ── 7. 验证 JSON-RPC 请求格式 ──
        # 写入了 3 个请求：initialize, tools/list, tools/call
        assert len(writes) == 3
        init_req = _json.loads(writes[0].strip())
        assert init_req["method"] == "initialize"
        assert init_req["params"]["clientInfo"]["name"] == "miracle-agent"

        list_req = _json.loads(writes[1].strip())
        assert list_req["method"] == "tools/list"

        call_req = _json.loads(writes[2].strip())
        assert call_req["method"] == "tools/call"
        assert call_req["params"]["name"] == "search"
        assert call_req["params"]["arguments"] == {"q": "MCP protocol"}

        # ── 8. 断开连接 ──
        client.disconnect()
        mock_proc.stdin.close.assert_called_once()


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
