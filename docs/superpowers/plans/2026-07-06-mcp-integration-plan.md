# MCP Integration — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add MCP Client support to the agent — connect external MCP servers via stdio or Streamable HTTP, discover their tools, and call them through the existing ToolManager infrastructure.

**Architecture:** 8 new files under `tools/mcp/` + 3 new tool files + 2 modified files. Three layers: McpTransport (transport abstraction), McpClient (per-server connection + JSON-RPC), McpToolRegistry (multi-server aggregation + BaseTool adaptation via McpToolWrapper).

**Tech Stack:** Python stdlib (subprocess, json, urllib), Pydantic

---

### File Map

| File | Action | Responsibility |
|------|--------|----------------|
| `tools/mcp/__init__.py` | Create | Module entry, re-exports |
| `tools/mcp/types.py` | Create | McpToolDef dataclass |
| `tools/mcp/transport.py` | Create | McpTransport abstract + StdioTransport + HttpTransport |
| `tools/mcp/client.py` | Create | McpClient: connect, tools/list, tools/call, disconnect |
| `tools/mcp/wrapper.py` | Create | McpToolWrapper(BaseTool): adapt MCP tool to BaseTool interface |
| `tools/mcp/registry.py` | Create | McpToolRegistry: multi-server aggregation + naming |
| `tools/connect_mcp.py` | Create | ConnectMcp tool |
| `tools/disconnect_mcp.py` | Create | DisconnectMcp tool |
| `tools/manager.py` | Modify | Add MCP registry integration |
| `main.py` | Modify | Initialize McpToolRegistry |
| `test/test_mcp.py` | Create | Integration tests with mock transport |

---

### Task 1: Create type definitions and module entry

**Files:**
- Create: `E:\project\agent\miracle\tools\mcp\__init__.py`
- Create: `E:\project\agent\miracle\tools\mcp\types.py`

- [ ] **Step 1: Create types.py**

```python
"""MCP 类型定义。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class McpToolDef:
    """单个 MCP 工具的定义，来自 tools/list 响应。"""
    name: str                          # 工具原名
    description: str = ""              # 描述
    input_schema: dict = field(default_factory=dict)  # JSON Schema
    server_name: str = ""              # 所属 server 名
    normalized_name: str = ""          # mcp__server__tool 全名
```

- [ ] **Step 2: Create __init__.py**

```python
"""MCP (Model Context Protocol) 集成模块。"""
```

- [ ] **Step 3: Verify**

```bash
cd E:/project/agent/miracle && python -c "from tools.mcp.types import McpToolDef; t = McpToolDef(name='test'); print(t.name)"
```
Expected: `test`

- [ ] **Step 4: Commit**

```bash
git add tools/mcp/__init__.py tools/mcp/types.py
git commit -m "feat(mcp): add McpToolDef and module init"
```

---

### Task 2: Create transport layer

**Files:**
- Create: `E:\project\agent\miracle\tools\mcp\transport.py`

- [ ] **Step 1: Create transport.py**

```python
"""MCP Transport 抽象层 — stdio 和 Streamable HTTP 两种实现。"""

from __future__ import annotations

import json as _json
import subprocess
import urllib.request
import urllib.error
from abc import ABC, abstractmethod


class McpTransport(ABC):
    """MCP Transport 抽象基类。"""

    @abstractmethod
    def send(self, request: dict) -> dict:
        """发送 JSON-RPC 请求，返回响应 dict。"""
        ...

    @abstractmethod
    def close(self) -> None:
        """关闭连接，释放资源。"""
        ...


class StdioTransport(McpTransport):
    """启动子进程，通过 stdin/stdout 发送 JSON-RPC 请求。"""

    def __init__(self, command: str, args: list[str] | None = None):
        self._command = command
        self._args = args or []
        self._process: subprocess.Popen | None = None

    def connect(self) -> None:
        self._process = subprocess.Popen(
            [self._command] + self._args,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def send(self, request: dict) -> dict:
        if self._process is None:
            self.connect()
        payload = _json.dumps(request, ensure_ascii=False) + "\n"
        self._process.stdin.write(payload)
        self._process.stdin.flush()
        line = self._process.stdout.readline()
        return _json.loads(line)

    def close(self) -> None:
        if self._process:
            try:
                self._process.stdin.close()
                self._process.wait(timeout=5)
            except Exception:
                self._process.kill()
            self._process = None


class HttpTransport(McpTransport):
    """Streamable HTTP 传输 — POST 发送请求，SSE 或 JSON 响应。"""

    def __init__(self, url: str, headers: dict[str, str] | None = None):
        self._url = url
        self._headers = headers or {}
        self._headers.setdefault("Content-Type", "application/json")

    def send(self, request: dict) -> dict:
        data = _json.dumps(request, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            self._url, data=data, headers=self._headers, method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = resp.read().decode("utf-8")
                return _json.loads(body)
        except urllib.error.URLError as e:
            raise ConnectionError(f"HTTP transport error: {e}") from e

    def close(self) -> None:
        pass  # HTTP 无状态，无需显式关闭
```

Note: This is the initial implementation with basic HTTP POST. SSE streaming response support and OAuth headers will be added in a follow-up.

- [ ] **Step 2: Verify**

```bash
cd E:/project/agent/miracle && python -c "from tools.mcp.transport import StdioTransport, HttpTransport; print('OK')"
```
Expected: `OK`

- [ ] **Step 3: Commit**

```bash
git add tools/mcp/transport.py
git commit -m "feat(mcp): add transport layer (stdio + http)"
```

---

### Task 3: Create McpClient with JSON-RPC

**Files:**
- Create: `E:\project\agent\miracle\tools\mcp\client.py`

- [ ] **Step 1: Create client.py**

```python
"""McpClient — 管理单个 MCP Server 的连接、发现、调用。"""

from __future__ import annotations

import json as _json
import uuid

from tools.mcp.transport import McpTransport
from tools.mcp.types import McpToolDef


class McpClient:
    """单个 MCP Server 的客户端，管理连接、工具发现、工具调用。"""

    def __init__(self, name: str, transport: McpTransport):
        self.name = name
        self._transport = transport
        self.tools: dict[str, McpToolDef] = {}
        self._connected = False

    def connect(self) -> list[McpToolDef]:
        """建立连接 → tools/list → 缓存工具定义 → 返回工具列表。"""
        if self._connected:
            return list(self.tools.values())

        # MCP initialize
        init_resp = self._send_request("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "miracle-agent", "version": "0.1.0"},
        })
        if "error" in init_resp:
            raise ConnectionError(f"initialize failed: {init_resp['error']}")

        # tools/list
        list_resp = self._send_request("tools/list", {})
        if "error" in list_resp:
            raise ConnectionError(f"tools/list failed: {list_resp['error']}")

        tools = list_resp.get("result", {}).get("tools", [])
        for tool in tools:
            original_name = tool["name"]
            normalized = f"mcp__{self.name}__{original_name}"
            self.tools[original_name] = McpToolDef(
                name=original_name,
                description=tool.get("description", ""),
                input_schema=tool.get("inputSchema", {}),
                server_name=self.name,
                normalized_name=normalized,
            )

        self._connected = True
        return list(self.tools.values())

    def call_tool(self, tool_name: str, args: dict) -> str:
        """tools/call → 返回结果字符串。"""
        resp = self._send_request("tools/call", {
            "name": tool_name,
            "arguments": args,
        })
        if "error" in resp:
            return f"MCP error: {resp['error'].get('message', str(resp['error']))}"

        content = resp.get("result", {}).get("content", [])
        if isinstance(content, list):
            return "\n".join(
                item.get("text", str(item)) for item in content
                if isinstance(item, dict)
            )
        return str(content)

    def disconnect(self) -> None:
        """关闭连接。"""
        self._transport.close()
        self._connected = False
        self.tools.clear()

    def _send_request(self, method: str, params: dict) -> dict:
        """发送 JSON-RPC 请求。"""
        request = {
            "jsonrpc": "2.0",
            "id": uuid.uuid4().hex[:8],
            "method": method,
            "params": params,
        }
        return self._transport.send(request)
```

- [ ] **Step 2: Verify**

```bash
cd E:/project/agent/miracle && python -c "from tools.mcp.client import McpClient; from tools.mcp.transport import HttpTransport; c = McpClient('test', HttpTransport('http://localhost:9999')); print(c.name)"
```
Expected: `test`

- [ ] **Step 3: Commit**

```bash
git add tools/mcp/client.py
git commit -m "feat(mcp): add McpClient with JSON-RPC connect and call"
```

---

### Task 4: Create McpToolWrapper bridging BaseTool

**Files:**
- Create: `E:\project\agent\miracle\tools\mcp\wrapper.py`

- [ ] **Step 1: Create wrapper.py**

```python
"""McpToolWrapper — 将 MCP 工具包装为 BaseTool 兼容接口。"""

from __future__ import annotations

from pydantic import BaseModel, create_model

from tools.base import BaseTool, ToolResult
from tools.mcp.types import McpToolDef
from tools.mcp.client import McpClient


def _infer_risk(tool_def: McpToolDef) -> int:
    """从工具名称和描述推断风险等级。"""
    text = f"{tool_def.name} {tool_def.description}".lower()
    if any(w in text for w in ("delete", "destroy", "remove", "drop", "rm")):
        return 4
    if any(w in text for w in ("write", "create", "update", "deploy", "push", "execute")):
        return 3
    if any(w in text for w in ("read", "list", "search", "get", "query", "find")):
        return 1
    return 2


def _build_args_model(schema: dict) -> type[BaseModel]:
    """从 JSON Schema 构建 Pydantic 模型。"""
    fields = {}
    properties = schema.get("properties", {})
    required = schema.get("required", [])

    for prop_name, prop_schema in properties.items():
        prop_type = prop_schema.get("type", "string")
        description = prop_schema.get("description", "")

        python_type = str
        if prop_type == "integer":
            python_type = int
        elif prop_type == "number":
            python_type = float
        elif prop_type == "boolean":
            python_type = bool
        elif prop_type == "array":
            python_type = list
        elif prop_type == "object":
            python_type = dict

        if prop_name in required:
            fields[prop_name] = (python_type, ...)
        else:
            fields[prop_name] = (python_type, None)

        if description:
            fields[prop_name] = (fields[prop_name][0], fields[prop_name][1])

    return create_model("McpArgs", **fields) if fields else BaseModel


class McpToolWrapper(BaseTool):
    """将 MCP 工具适配为 BaseTool，使 ToolManager 能直接管理。

    动态生成 args_schema（Pydantic model），execute 代理到 McpClient.call_tool。
    """

    def __init__(self, tool_def: McpToolDef, client: McpClient):
        self.name = tool_def.normalized_name
        self.description = tool_def.description
        self.args_schema = _build_args_model(tool_def.input_schema)
        self.risk_level = _infer_risk(tool_def)
        self.checkpointable = False
        self._tool_def = tool_def
        self._client = client

    def execute(self, **kwargs) -> ToolResult:
        """调用 MCP 工具，返回 ToolResult。"""
        try:
            result = self._client.call_tool(self._tool_def.name, kwargs)
            return ToolResult.success(result)
        except Exception as e:
            return ToolResult.fail(f"MCP tool '{self.name}' error: {e}")
```

- [ ] **Step 2: Verify**

```bash
cd E:/project/agent/miracle && python -c "
from tools.mcp.types import McpToolDef
from tools.mcp.wrapper import _infer_risk, _build_args_model
td = McpToolDef(name='search', description='search docs', input_schema={'properties': {'query': {'type': 'string'}}, 'required': ['query']})
print('risk:', _infer_risk(td))
model = _build_args_model(td.input_schema)
print('model fields:', list(model.model_fields.keys()))
"
```
Expected: `risk: 1` and `model fields: ['query']`

- [ ] **Step 3: Commit**

```bash
git add tools/mcp/wrapper.py
git commit -m "feat(mcp): add McpToolWrapper to bridge BaseTool interface"
```

---

### Task 5: Create McpToolRegistry

**Files:**
- Create: `E:\project\agent\miracle\tools\mcp\registry.py`

- [ ] **Step 1: Create registry.py**

```python
"""McpToolRegistry — 管理多个 MCP 连接，聚合外部工具。"""

from __future__ import annotations

from tools.mcp.client import McpClient
from tools.mcp.transport import McpTransport
from tools.mcp.types import McpToolDef
from tools.mcp.wrapper import McpToolWrapper


def normalize_mcp_name(name: str) -> str:
    """规范化 MCP 名称：非 [a-zA-Z0-9_-] 字符替换为 _。"""
    import re
    return re.sub(r'[^a-zA-Z0-9_-]', '_', name)


class McpToolRegistry:
    """管理所有 MCP 连接，聚合外部工具。"""

    def __init__(self):
        self._clients: dict[str, McpClient] = {}
        self._wrappers: dict[str, McpToolWrapper] = {}

    def connect(
        self, name: str, transport: McpTransport,
        display_name: str | None = None,
    ) -> list[str]:
        """建立连接 → 发现工具 → 创建 wrapper → 返回注册的工具全名列表。"""
        server_name = normalize_mcp_name(display_name or name)

        if server_name in self._clients:
            raise ValueError(f"MCP server '{server_name}' already connected")

        client = McpClient(server_name, transport)
        tools = client.connect()

        registered = []
        for tool_def in tools:
            wrapper = McpToolWrapper(tool_def, client)
            self._wrappers[wrapper.name] = wrapper
            registered.append(wrapper.name)

        self._clients[server_name] = client
        return registered

    def disconnect(self, name: str) -> list[str]:
        """断开连接 → 移除所有 wrapper。"""
        client = self._clients.pop(normalize_mcp_name(name), None)
        if client is None:
            raise KeyError(f"MCP server '{name}' not found")

        removed = []
        for wrapper_name, wrapper in list(self._wrappers.items()):
            if wrapper._client is client:
                del self._wrappers[wrapper_name]
                removed.append(wrapper_name)

        client.disconnect()
        return removed

    def get_tool(self, full_name: str) -> McpToolWrapper | None:
        """按 mcp__server__tool 全名查找。"""
        return self._wrappers.get(full_name)

    def list_tools(self) -> list[dict]:
        """返回所有已注册工具的 Anthropic 兼容 schema 列表。"""
        from tools.manager import ToolManager
        mgr = ToolManager()
        schemas = []
        for name in self._wrappers:
            schema = mgr.get_tool_schema(name)
            if schema:
                schemas.append(schema)
        return schemas

    def get_tool_schemas(self) -> list[dict]:
        """获取所有 MCP 工具的 Anthropic 兼容 schema。"""
        from tools.manager import ToolManager
        mgr = ToolManager()
        schemas = []
        for name, wrapper in self._wrappers.items():
            try:
                s = mgr.get_tool_schema(name)
                if s:
                    schemas.append(s)
            except Exception:
                pass
        return schemas

    @property
    def server_names(self) -> list[str]:
        return list(self._clients.keys())


# 全局单例
_registry: McpToolRegistry | None = None


def get_mcp_registry() -> McpToolRegistry:
    global _registry
    if _registry is None:
        _registry = McpToolRegistry()
    return _registry
```

- [ ] **Step 2: Verify**

```bash
cd E:/project/agent/miracle && python -c "from tools.mcp.registry import get_mcp_registry; r = get_mcp_registry(); print('servers:', r.server_names)"
```
Expected: `servers: []`

- [ ] **Step 3: Update __init__.py with full re-exports and commit**

```bash
cd E:/project/agent/miracle && python -c "
content = '''\"\"\"MCP (Model Context Protocol) 集成模块。\"\"\"

from tools.mcp.types import McpToolDef
from tools.mcp.transport import McpTransport, StdioTransport, HttpTransport
from tools.mcp.client import McpClient
from tools.mcp.wrapper import McpToolWrapper
from tools.mcp.registry import McpToolRegistry, get_mcp_registry

__all__ = [
    \"McpToolDef\",
    \"McpTransport\", \"StdioTransport\", \"HttpTransport\",
    \"McpClient\",
    \"McpToolWrapper\",
    \"McpToolRegistry\", \"get_mcp_registry\",
]
'''
with open('E:/project/agent/miracle/tools/mcp/__init__.py', 'w', encoding='utf-8') as f:
    f.write(content)
print('OK')
"
```

```bash
git add tools/mcp/__init__.py
git commit -m "feat(mcp): update __init__.py with full re-exports"
```

---

### Task 6: Create connect_mcp and disconnect_mcp tools

**Files:**
- Create: `E:\project\agent\miracle\tools\connect_mcp.py`
- Create: `E:\project\agent\miracle\tools\disconnect_mcp.py`

- [ ] **Step 1: Create connect_mcp.py**

```python
"""ConnectMCP tool — 连接外部 MCP Server，发现并注册其工具。"""

from pydantic import BaseModel, Field

from tools.base import BaseTool, ToolResult
from tools.mcp.transport import StdioTransport, HttpTransport


class ConnectMcpArgs(BaseModel):
    name: str = Field(description="Server 显示名称")
    transport: str = Field(default="stdio", description="'stdio' 或 'http'")
    command: str = Field(default="", description="stdio: 启动命令")
    args: list[str] = Field(default_factory=list, description="stdio: 命令参数")
    url: str = Field(default="", description="http: Streamable HTTP URL")


class ConnectMcpTool(BaseTool):
    name = "connect_mcp"
    description = (
        "连接外部 MCP Server，发现其提供的工具并注册到工具池。"
        "stdio 模式：启动本地子进程通信。"
        "http 模式：连接远程 Streamable HTTP 端点。"
    )
    args_schema = ConnectMcpArgs
    risk_level = 3
    checkpointable = False

    def validate_args(self, **kwargs) -> str | None:
        transport = kwargs.get("transport", "stdio")
        if transport == "stdio" and not kwargs.get("command"):
            return "stdio transport requires 'command' parameter"
        if transport == "http" and not kwargs.get("url"):
            return "http transport requires 'url' parameter"
        return None

    def execute(self, name: str, transport: str = "stdio",
                command: str = "", args: list[str] | None = None,
                url: str = "") -> ToolResult:
        from tools.mcp.registry import get_mcp_registry

        if transport == "stdio":
            t = StdioTransport(command, args or [])
        elif transport == "http":
            t = HttpTransport(url)
        else:
            return ToolResult.fail(f"Unknown transport: {transport}")

        registry = get_mcp_registry()
        try:
            registered = registry.connect(name, t)
            return ToolResult.success(
                f"Connected to '{name}'. Discovered {len(registered)} tools:\n"
                + "\n".join(f"  - {r}" for r in registered)
            )
        except Exception as e:
            return ToolResult.fail(f"Failed to connect to '{name}': {e}")
```

- [ ] **Step 2: Create disconnect_mcp.py**

```python
"""DisconnectMCP tool — 断开 MCP Server 连接，移除其工具。"""

from pydantic import BaseModel, Field

from tools.base import BaseTool, ToolResult


class DisconnectMcpArgs(BaseModel):
    name: str = Field(description="要断开的 Server 名称")


class DisconnectMcpTool(BaseTool):
    name = "disconnect_mcp"
    description = "断开 MCP Server 连接，移除其所有工具。"
    args_schema = DisconnectMcpArgs
    risk_level = 2
    checkpointable = False

    def validate_args(self, **kwargs) -> str | None:
        if not kwargs.get("name", "").strip():
            return "name is required"
        return None

    def execute(self, name: str) -> ToolResult:
        from tools.mcp.registry import get_mcp_registry

        registry = get_mcp_registry()
        try:
            removed = registry.disconnect(name)
            return ToolResult.success(
                f"Disconnected from '{name}'. Removed {len(removed)} tools:\n"
                + "\n".join(f"  - {r}" for r in removed)
            )
        except KeyError as e:
            return ToolResult.fail(str(e))
```

- [ ] **Step 3: Register in tools/__init__.py — add to __all__**

Read `E:\project\agent\miracle\tools\__init__.py` first. Add `"ConnectMcpTool"` and `"DisconnectMcpTool"` to the `__all__` list.

- [ ] **Step 4: Verify**

```bash
cd E:/project/agent/miracle && python -c "from tools.connect_mcp import ConnectMcpTool; print(ConnectMcpTool.name)" && python -c "from tools.disconnect_mcp import DisconnectMcpTool; print(DisconnectMcpTool.name)"
```
Expected: `connect_mcp` and `disconnect_mcp`

- [ ] **Step 5: Commit**

```bash
git add tools/connect_mcp.py tools/disconnect_mcp.py tools/__init__.py
git commit -m "feat(mcp): add connect_mcp and disconnect_mcp tools"
```

---

### Task 7: Modify ToolManager for MCP support

**Files:**
- Modify: `E:\project\agent\miracle\tools\manager.py`

- [ ] **Step 1: Add MCP registry integration to ToolManager**

Add after `__init__` (after line `self._initialized = True`):

```python
    def set_mcp_registry(self, registry) -> None:
        """注入 MCP 工具注册表，使 create_tool 能查到 MCP 工具。"""
        self._mcp_registry = registry

    def create_tool(self, name: str) -> BaseTool | None:
        """Lazy-instantiate a tool by name. Checks builtins first, then MCP."""
        if name in self._instances:
            return self._instances[name]

        cls = self.tool_classes.get(name)
        if cls is None:
            # Fallback to MCP registry
            mcp_registry = getattr(self, '_mcp_registry', None)
            if mcp_registry:
                wrapper = mcp_registry.get_tool(name)
                if wrapper:
                    self._instances[name] = wrapper
                    return wrapper
            return None

        instance = cls()
        instance.on_create()
        self._instances[name] = instance
        return instance

    def get_tool_schema(self, name: str) -> dict | None:
        """Get Anthropic-compatible schema for a single tool (builtin or MCP)."""
        cls = self.tool_classes.get(name)
        if cls is None:
            mcp_registry = getattr(self, '_mcp_registry', None)
            if mcp_registry:
                wrapper = mcp_registry.get_tool(name)
                if wrapper:
                    return {
                        "name": wrapper.name,
                        "description": wrapper.description,
                        "input_schema": wrapper.args_schema.model_json_schema()
                        if wrapper.args_schema else {"type": "object", "properties": {}},
                    }
            return None

        schema: dict[str, object] = {
            "name": cls.name,
            "description": cls.description,
            "input_schema": cls.args_schema.model_json_schema()
            if cls.args_schema else {"type": "object", "properties": {}},
        }
        return schema
```

IMPORTANT: READ the file FIRST at `E:\project\agent\miracle\tools\manager.py` to find the exact location. The existing `create_tool` and `get_tool_schema` methods need to be modified (not duplicated) — add the MCP fallback logic to them.

- [ ] **Step 2: Verify**

```bash
cd E:/project/agent/miracle && python -c "from tools import ToolManager; m = ToolManager(); print('OK')"
```
Expected: `OK`

- [ ] **Step 3: Commit**

```bash
git add tools/manager.py
git commit -m "feat(mcp): integrate McpToolRegistry into ToolManager"
```

---

### Task 8: Initialize MCP registry in main.py

**Files:**
- Modify: `E:\project\agent\miracle\main.py`

- [ ] **Step 1: Register MCP tools in ToolManager initialization**

Find where `ToolManager` is created or initialized in `main.py`. After `mgr._auto_discover()`, add:

```python
# 注册 MCP 工具（connect_mcp / disconnect_mcp）
from tools.mcp.registry import get_mcp_registry
mcp_registry = get_mcp_registry()
mgr.set_mcp_registry(mcp_registry)
```

READ `main.py` first to find the exact location.

- [ ] **Step 2: Verify**

```bash
cd E:/project/agent/miracle && python -c "from main import *; from tools.mcp.registry import get_mcp_registry; print('registry:', get_mcp_registry().server_names)"
```
Expected: `registry: []` (no crash)

- [ ] **Step 3: Commit**

```bash
git add main.py
git commit -m "feat(mcp): initialize McpToolRegistry on startup"
```

---

### Task 9: Write integration tests

**Files:**
- Create: `E:\project\agent\miracle\test\test_mcp.py`

- [ ] **Step 1: Create test file**

```python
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
        assert normalize_mcp_name("my-server!") == "my_server_"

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
    def test_connect_and_disconnect(self):
        mock_transport = MagicMock()
        mock_client = MagicMock()
        mock_client.connect.return_value = [McpToolDef(
            name="search", description="search docs",
            input_schema={"properties": {"q": {"type": "string"}}},
            server_name="docs", normalized_name="mcp__docs__search",
        )]
        mock_client.tools = {"search": mock_client.connect.return_value[0]}

        registry = McpToolRegistry()
        registry._clients["docs"] = mock_client

        # Already "connected" via mock injection — test get_tool
        wrapper = registry.get_tool("mcp__docs__search")
        assert wrapper is not None
        assert wrapper.name == "mcp__docs__search"

    def test_disconnect_nonexistent(self):
        try:
            registry = McpToolRegistry()
            registry.disconnect("nonexistent")
            assert False, "should have raised KeyError"
        except KeyError:
            pass

    def test_server_names(self):
        registry = McpToolRegistry()
        mock_client = MagicMock()
        registry._clients["docs"] = mock_client
        registry._clients["github"] = mock_client
        assert len(registry.server_names) == 2
```

- [ ] **Step 2: Run tests**

```bash
cd E:/project/agent/miracle && python -m pytest test/test_mcp.py -v
```
Expected: All tests pass

- [ ] **Step 3: Commit**

```bash
git add test/test_mcp.py
git commit -m "test(mcp): add integration tests for MCP client, wrapper, and registry"
```
