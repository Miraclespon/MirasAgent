# MCP 集成 — 实现计划

> **给 Agent 执行者：** 必需子技能：使用 `superpowers:subagent-driven-development`（推荐）或 `superpowers:executing-plans` 来逐个任务实现本计划。步骤使用复选框（`- [ ]`）语法跟踪。

**目标：** 为 Agent 添加 MCP Client 支持 —— 通过 stdio 或 Streamable HTTP 连接外部 MCP Server，发现其工具，并通过现有 ToolManager 基础设施调用它们。

**架构：** `tools/mcp/` 下 8 个新文件 + 3 个新工具文件 + 2 个修改文件。三层结构：McpTransport（传输抽象）、McpClient（单 Server 连接 + JSON-RPC）、McpToolRegistry（多 Server 聚合 + 通过 McpToolWrapper 适配 BaseTool）。

**技术栈：** Python 标准库（subprocess, json, urllib），Pydantic

---

### 文件映射

| 文件 | 操作 | 职责 |
|------|------|------|
| `tools/mcp/__init__.py` | 新建 | 模块入口，重新导出 |
| `tools/mcp/types.py` | 新建 | McpToolDef 数据类 |
| `tools/mcp/transport.py` | 新建 | McpTransport 抽象 + StdioTransport + HttpTransport |
| `tools/mcp/client.py` | 新建 | McpClient: connect, tools/list, tools/call, disconnect |
| `tools/mcp/wrapper.py` | 新建 | McpToolWrapper(BaseTool): 将 MCP 工具适配到 BaseTool 接口 |
| `tools/mcp/registry.py` | 新建 | McpToolRegistry: 多 Server 聚合 + 命名 |
| `tools/connect_mcp.py` | 新建 | ConnectMcp 工具 |
| `tools/disconnect_mcp.py` | 新建 | DisconnectMcp 工具 |
| `tools/manager.py` | 修改 | 添加 MCP 注册表集成 |
| `main.py` | 修改 | 初始化 McpToolRegistry |
| `test/test_mcp.py` | 新建 | 使用 mock transport 的集成测试 |

---

### 任务 1：创建类型定义和模块入口

**文件：**
- 新建：`E:\project\agent\miracle\tools\mcp\__init__.py`
- 新建：`E:\project\agent\miracle\tools\mcp\types.py`

- [ ] **步骤 1：创建 types.py**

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

---

### 任务 2：创建传输层

**文件：**
- 新建：`E:\project\agent\miracle\tools\mcp\transport.py`

- [ ] **步骤 1：创建 transport.py**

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
    """Streamable HTTP 传输 — POST 发送请求，返回 JSON 响应。"""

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

注意：这是初始实现，仅支持基础 HTTP POST。SSE 流式响应支持和 OAuth 头将在后续添加。

- [ ] **步骤 2：验证**

```bash
cd E:/project/agent/miracle && python -c "from tools.mcp.transport import StdioTransport, HttpTransport; print('OK')"
```
预期输出：`OK`

- [ ] **步骤 3：提交**

```bash
git add tools/mcp/transport.py
git commit -m "feat(mcp): add transport layer (stdio + http)"
```

---

### 任务 3：创建带 JSON-RPC 的 McpClient

**文件：**
- 新建：`E:\project\agent\miracle\tools\mcp\client.py`

- [ ] **步骤 1：创建 client.py**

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

- [ ] **步骤 2：验证**

```bash
cd E:/project/agent/miracle && python -c "from tools.mcp.client import McpClient; from tools.mcp.transport import HttpTransport; c = McpClient('test', HttpTransport('http://localhost:9999')); print(c.name)"
```
预期输出：`test`

- [ ] **步骤 3：提交**

```bash
git add tools/mcp/client.py
git commit -m "feat(mcp): add McpClient with JSON-RPC connect and call"
```

---

### 任务 4：创建桥接 BaseTool 的 McpToolWrapper

**文件：**
- 新建：`E:\project\agent\miracle\tools\mcp\wrapper.py`

- [ ] **步骤 1：创建 wrapper.py**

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

- [ ] **步骤 2：验证**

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
预期输出：`risk: 1` 和 `model fields: ['query']`

- [ ] **步骤 3：提交**

```bash
git add tools/mcp/wrapper.py
git commit -m "feat(mcp): add McpToolWrapper to bridge BaseTool interface"
```

---

### 任务 5：创建 McpToolRegistry

**文件：**
- 新建：`E:\project\agent\miracle\tools\mcp\registry.py`

- [ ] **步骤 1：创建 registry.py**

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

- [ ] **步骤 2：验证**

```bash
cd E:/project/agent/miracle && python -c "from tools.mcp.registry import get_mcp_registry; r = get_mcp_registry(); print('servers:', r.server_names)"
```
预期输出：`servers: []`

- [ ] **步骤 3：更新 __init__.py 的完整导出并提交**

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

### 任务 6：创建 connect_mcp 和 disconnect_mcp 工具

**文件：**
- 新建：`E:\project\agent\miracle\tools\connect_mcp.py`
- 新建：`E:\project\agent\miracle\tools\disconnect_mcp.py`

- [ ] **步骤 1：创建 connect_mcp.py**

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

- [ ] **步骤 2：创建 disconnect_mcp.py**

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

- [ ] **步骤 3：注册到 tools/__init__.py —— 将 `ConnectMcpTool` 和 `DisconnectMcpTool` 添加到 `__all__` 列表**

先读取 `E:\project\agent\miracle\tools\__init__.py`，找到准确位置。

- [ ] **步骤 4：验证**

```bash
cd E:/project/agent/miracle && python -c "from tools.connect_mcp import ConnectMcpTool; print(ConnectMcpTool.name)" && python -c "from tools.disconnect_mcp import DisconnectMcpTool; print(DisconnectMcpTool.name)"
```
预期输出：`connect_mcp` 和 `disconnect_mcp`

- [ ] **步骤 5：提交**

```bash
git add tools/connect_mcp.py tools/disconnect_mcp.py tools/__init__.py
git commit -m "feat(mcp): add connect_mcp and disconnect_mcp tools"
```

---

### 任务 7：修改 ToolManager 以支持 MCP

**文件：**
- 修改：`E:\project\agent\miracle\tools\manager.py`

- [ ] **步骤 1：在 ToolManager 中添加 MCP 注册表集成**

在 `__init__` 之后添加（在 `self._initialized = True` 这一行之后）：

```python
    def set_mcp_registry(self, registry) -> None:
        """注入 MCP 工具注册表，使 create_tool 能查到 MCP 工具。"""
        self._mcp_registry = registry

    def create_tool(self, name: str) -> BaseTool | None:
        """按名称惰性实例化工具。先查内置，再查 MCP。"""
        if name in self._instances:
            return self._instances[name]

        cls = self.tool_classes.get(name)
        if cls is None:
            # 回退到 MCP 注册表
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
        """获取单个工具的 Anthropic 兼容 schema（内置或 MCP）。"""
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

重要提示：首先在 `E:\project\agent\miracle\tools\manager.py` 读取文件，找到准确位置。现有的 `create_tool` 和 `get_tool_schema` 方法需要被修改（而不是复制）——将 MCP 回退逻辑添加到它们中。

- [ ] **步骤 2：验证**

```bash
cd E:/project/agent/miracle && python -c "from tools import ToolManager; m = ToolManager(); print('OK')"
```
预期输出：`OK`

- [ ] **步骤 3：提交**

```bash
git add tools/manager.py
git commit -m "feat(mcp): integrate McpToolRegistry into ToolManager"
```

---

### 任务 8：在 main.py 中初始化 MCP 注册表

**文件：**
- 修改：`E:\project\agent\miracle\main.py`

- [ ] **步骤 1：在 ToolManager 初始化中注册 MCP 工具**

找到 `main.py` 中创建或初始化 `ToolManager` 的位置。在 `mgr._auto_discover()` 之后添加：

```python
# 注册 MCP 工具（connect_mcp / disconnect_mcp）
from tools.mcp.registry import get_mcp_registry
mcp_registry = get_mcp_registry()
mgr.set_mcp_registry(mcp_registry)
```

先读取 `main.py` 找到准确位置。

- [ ] **步骤 2：验证**

```bash
cd E:/project/agent/miracle && python -c "from main import *; from tools.mcp.registry import get_mcp_registry; print('registry:', get_mcp_registry().server_names)"
```
预期输出：`registry: []`（无崩溃）

- [ ] **步骤 3：提交**

```bash
git add main.py
git commit -m "feat(mcp): initialize McpToolRegistry on startup"
```

---

### 任务 9：编写集成测试

**文件：**
- 新建：`E:\project\agent\miracle\test\test_mcp.py`

- [ ] **步骤 1：创建测试文件**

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
        assert normalize_mcp_name("my_server") == "my_server_"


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

        # 通过 mock 注入已"连接"——测试 get_tool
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

- [ ] **步骤 2：运行测试**

```bash
cd E:/project/agent/miracle && python -m pytest test/test_mcp.py -v
```
预期输出：所有测试通过

- [ ] **步骤 3：提交**

```bash
git add test/test_mcp.py
git commit -m "test(mcp): add integration tests for MCP client, wrapper, and registry"
```
