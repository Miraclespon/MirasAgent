# Agent MCP 集成设计

## 概述

为 agent 添加 MCP（Model Context Protocol）协议支持，使 agent 能通过标准协议连接外部 MCP Server，动态发现和调用远程工具。同时支持将 agent 自身工具暴露为 MCP Server。

本次实现范围：**MCP Client** 端。Server 端留待后续。

## 一、整体架构

```
Agent Loop
  │
  ToolManager
  ├── BaseTool (内置: bash, read, write, ...)
  ├── McpToolWrapper (mcp__github__create_issue)
  ├── McpToolWrapper (mcp__docs__search)
  └── McpToolWrapper (mcp__deploy__trigger)
       │
       ▼
McpToolRegistry  ←── 多连接聚合，命名空间管理
  ├── McpClient("github", StdioTransport)
  ├── McpClient("docs", HttpTransport)
  └── McpClient("deploy", HttpTransport)
```

**三层结构：**

1. **McpClient** — 管理单个 MCP Server 的连接、工具发现、工具调用。支持 stdio 和 Streamable HTTP 两种 transport
2. **McpToolRegistry** — 管理多个 MCP 连接，聚合所有外部工具，负责命名空间隔离
3. **McpToolWrapper(BaseTool)** — 单个 MCP 工具的代理，兼容现有 BaseTool 接口

**新增工具：**

- `connect_mcp` — 连接 MCP Server，发现工具，注册
- `disconnect_mcp` — 断开连接，清理工具

## 二、基础

### McpToolDef

```python
@dataclass
class McpToolDef:
    name: str                               # 工具原名
    description: str                        # 描述
    input_schema: dict                      # JSON Schema
    server_name: str                        # 所属 server
    normalized_name: str                    # 规范化后（mcp__server__tool）
```

### McpToolWrapper

将远程 MCP 工具适配为 `BaseTool` 子类。

- `__init__` 中将原始 JSON Schema 转为 Pydantic model，

- `execute()` 委托 `McpClient.call_tool()` 发送 `tools/call` JSON-RPC。

```python
class McpToolWrapper(BaseTool):
    """将 MCP 工具包装为 BaseTool，使 ToolManager 能直接管理。"""

    def __init__(self, tool_def: McpToolDef, client: McpClient):
        self.name = tool_def.normalized_name
        self.description = tool_def.description
        # 将 input_schema 转化为 Pydantic model
        self.args_schema = build_pydantic_model(tool_def.input_schema)
        self.risk_level = infer_risk(tool_def)
        self._tool_def = tool_def
        self._client = client

    def execute(self, **kwargs) -> ToolResult:
        # 调用client的call_tool方法
        raw = self._client.call_tool(self._tool_def.name, kwargs)
        return ToolResult.success(raw)
```

LLM 通过 `mcp__server__tool` 全名调用时，`ToolManager` 路由至此 wrapper，最终转为 `tools/call` 请求发给远程 MCP Server。

### MCPClient

```python
class McpClient:
    """单个 MCP Server 的客户端，管理连接、工具发现、工具调用。"""

    def __init__(self, name: str, transport: McpTransport):
        self.name = name                        # server 名称
        self._transport = transport              # stdio 或 http
        self.tools: dict[str, McpToolDef] = {}   # tools/list 发现到的工具

    def connect(self) -> list[McpToolDef]:
        """建立连接 → tools/list → 缓存工具定义 → 返回工具列表"""

    def call_tool(self, tool_name: str, args: dict) -> str:
        """调用mcp_tool, tools/call → 返回结果字符串"""

    def disconnect(self) -> None:
        """关闭连接，清理资源"""
```

### McpTransport 

```python
class McpTransport(ABC):
    """MCP Transport 抽象层。"""
    @abstractmethod
    def send(self, request: dict) -> dict: ...
    @abstractmethod
    def close(self) -> None: ...

# 本地 MCP Server（CLI 工具）
class StdioTransport(McpTransport):
    """启动子进程，stdin/stdout JSON-RPC 通信。"""
    def __init__(self, command: str, args: list[str]):
        self._process = subprocess.Popen(...)
# 远程 MCP Server
class HttpTransport(McpTransport):
    """Streamable HTTP（POST + SSE 响应）。"""
    def __init__(self, url: str, headers: dict = None):
        ...
```

### McpToolRegistry

```python
class McpToolRegistry:
    """管理所有 MCP 连接，聚合外部工具。"""

    def __init__(self):
        # 管理所有的 clients
        self._clients: dict[str, McpClient] = {}
        # 管理所有的 wrapper
        self._wrappers: dict[str, McpToolWrapper] = {}

    def connect(self, name: str, transport: McpTransport) -> list[str]:
        """建立连接 → 发现工具 → 创建 wrapper → 返回注册的工具全名列表"""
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
        """断开连接 → 移除该 server 所有 wrapper"""

    def get_tool(self, full_name: str) -> McpToolWrapper | None:
        """按 mcp__server__tool 全名查找"""

    def list_tools(self) -> list[dict]:
        """列出所有已注册的工具 schema"""
```

### 工具命名规则

```python
def normalize_mcp_name(name: str) -> str:
    """规范化 MCP 名称：非 [a-zA-Z0-9_-] 字符替换为 _。"""
    return re.sub(r'[^a-zA-Z0-9_-]', '_', name)
```

```
mcp__{normalized_server}__{normalized_tool}
所有非 [a-zA-Z0-9_-] 字符 → "_"

例如：一个"weather天气助手"的mcp中有一个工具get_weather
weather天气助手 -> weather____
get_weather -> mcp__weather______get_weather
```

与 Claude Code 的 `mcp__server__tool` 前缀规范保持一致。

### 风险推断

从工具 description 和名称推断 risk_level：

- 含 `delete`、`destroy`、`rm` → risk_level 4
- 含 `write`、`create`、`update`、`deploy` → risk_level 3
- 含 `read`、`list`、`search`、`get` → risk_level 1
- 默认 → risk_level 2

```python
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
```

在之前的`McpToolWrapper`有：

```python
class McpToolWrapper(BaseTool):
    """将 MCP 工具包装为 BaseTool，使 ToolManager 能直接管理。"""

    def __init__(self, tool_def: McpToolDef, client: McpClient):
        # ......
        self.risk_level = infer_risk(tool_def)
        # ......
```

然后根据会在hooks的PRE_TOOL_USE处调用**权限认证`permission_hook`**

### ToolManager 集成

ToolManager 新增 `_mcp_registry` 引用，工具查找时**先查本地 → 再查 MCP**：

```python
class ToolManager:
    def set_mcp_registry(self, registry: McpToolRegistry):
        self._mcp_registry = registry

    def create_tool(self, name: str) -> BaseTool | None:
        # 先查本地（tool_classes，来自 __all__）
        if name in self.tool_classes:
            ...
        # 再查 MCP（_wrappers 字典精确匹配）
        if self._mcp_registry:
            return self._mcp_registry.get_tool(name)
        return None
```

MCP 工具名（`mcp__server__tool`）不可能出现在本地工具的 `__all__` 中，所以必然走 MCP 回退路径。执行时 `ToolManager` 只根据名字路由，对工具类型无感知。







## 四、connect_mcp 和 disconnect_mcp 工具

```python
class ConnectMcpArgs(BaseModel):
    name: str     # server 名称（alias）
    transport: str = "stdio"  # "stdio" | "http"
    command: str = ""         # stdio: 启动命令
    args: list[str] = []      # stdio: 命令参数
    url: str = ""             # http: URL
    headers: dict = {}        # http: 请求头

class DisconnectMcpArgs(BaseModel):
    name: str     # server 名称
```

`connect_mcp` 执行时：
1. 根据 transport 类型创建 McpTransport
2. 连接 → tools/list → 发现工具
3. 注册到 McpToolRegistry
4. agent_loop 中更新 tool_schemas（去缓存，类似 s19 的模式）

## 流程

### 连接阶段

```
用户: "连接 GitHub MCP server"

  agent_loop:
    LLM → connect_mcp(name="github", transport="stdio",
                      command="npx", args=["-y", "@modelcontextprotocol/server-github"])
      │
      ▼
    ConnectMcpTool.execute()
      │
      ├─ StdioTransport("npx", ["-y", ...]).connect()
      │    └─ subprocess.Popen(stdin=PIPE, stdout=PIPE)  ← 启动子进程
      │
      ├─ McpClient("github", transport).connect()
      │    │
      │    ├─ send JSON-RPC → {"method": "initialize", ...}
      │    │     │ 子进程 stdin 写入 → stdout 读出 {"result": {...}}
      │    │     └─ protocol version 协商完成
      │    │
      │    ├─ send JSON-RPC → {"method": "tools/list", ...}
      │    │     │ 子进程返回工具列表
      │    │     └─ 遍历每个 tool:
      │    │          name="create_issue"
      │    │          description=...
      │    │          inputSchema={...}
      │    │          normalized_name → "mcp__github__create_issue"
      │    │
      │    └─ self.tools["create_issue"] = McpToolDef(...)
      │
      ├─ McpToolRegistry.connect(name, transport)
      │    │
      │    ├─ McpToolWrapper(tool_def, client)  ← 为每个工具创建 wrapper
      │    │    ├─ name = "mcp__github__create_issue"
      │    │    ├─ args_schema = create_model("McpArgs", query=str, ...)
      │    │    └─ risk_level = infer_risk() → 3（含 "create"）
      │    │
      │    └─ self._wrappers["mcp__github__create_issue"] = wrapper
      │
      └─ return "Connected. Discovered 3 tools: ..."
```

### 调用阶段

```
用户: "帮我在 GitHub 上创建一个 issue"

  agent_loop:
    LLM 在 tool_schemas 中看到 "mcp__github__create_issue"
    LLM → mcp__github__create_issue(title="...", body="...")
      │
      ▼
    ToolManager.create_tool("mcp__github__create_issue")
      │  ┌─ tool_classes 中找不到（不是内置工具）
      │  └─ _mcp_registry.get_tool("mcp__github__create_issue")
      │        └─ _wrappers["mcp__github__create_issue"] → McpToolWrapper
      │
      ▼
    McpToolWrapper.execute(title="...", body="...")
      │
      ├─ self._client.call_tool("create_issue", {"title": ..., "body": ...})
      │    │
      │    └─ send JSON-RPC → {"method": "tools/call",
      │                        "params": {"name": "create_issue",
      │                                   "arguments": {...}}}
      │         │
      │         ▼ 子进程 stdin 写入
      │         stdout 读出 → {"result": {"content": [{"text": "Issue #42 created"}]}}
      │
      └─ return ToolResult.success("Issue #42 created")
```

### 断开阶段

```
用户: "断开 GitHub"

  LLM → disconnect_mcp(name="github")
    │
    ├─ registry.disconnect("github")
    │    ├─ self._clients.pop("github") → McpClient
    │    ├─ 遍历 _wrappers，删除所有 _client == 该 client 的 wrapper
    │    └─ client.disconnect()
    │         └─ transport.close() → 子进程 SIGTERM → SIGKILL
    │
    └─ return "Disconnected. Removed 3 tools."
```
