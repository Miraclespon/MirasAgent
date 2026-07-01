# Tools 模块改造设计

将单文件 `tools.py`（406行）拆分为 `tools/` 包，引入 BaseTool、ToolResult、ToolManager、生命周期钩子和辅助设施，对齐 CowAgent 架构。

## 改造目标

1. 单文件 → 包，每个工具独立文件
2. BaseTool 抽象基类统一接口 + 5 个生命周期钩子
3. Pydantic BaseModel 定义参数（自动生成 JSON Schema，替代 LangChain @tool）
4. ToolManager 单例：自动注册 + 懒实例化
5. ToolResult 结构化返回值
6. 引入截断、进度回调等辅助设施

## 目录结构

```
tools/
├── __init__.py          # 导出 ToolManager 单例, TOOLS/TOOL_HANDLERS 兼容旧代码
├── base.py              # BaseTool + ToolResult
├── manager.py           # ToolManager 单例
├── utils.py             # truncate_head/tail, safe_path, diff
├── bash.py              # BashTool
├── read.py              # ReadTool
├── write.py             # WriteTool
├── edit.py              # EditTool
├── glob.py              # GlobTool
├── grep.py              # GrepTool
├── todo_write.py        # TodoWriteTool
├── subagent.py          # SubagentTool
├── load_skill.py        # LoadSkillTool
├── compact.py           # CompactTool
├── task.py              # CreateTask + ListTasks + GetTask + ClaimTask + CompleteTask
└── multi_agent.py       # SpawnTeammate + SendMessage + ... (9个)
```

## BaseTool + ToolResult

```python
class ToolResult:
    status: str           # "success" | "error"
    result: Any           # 主载荷
    ext_data: dict        # 额外元数据（截断信息等）

    @staticmethod
    def success(result: Any, **ext) -> "ToolResult": ...
    @staticmethod
    def fail(message: str, **ext) -> "ToolResult": ...


class BaseTool(ABC):
    name: str                    # 工具名
    description: str             # 一句话描述
    args_schema: type[BaseModel] # Pydantic，自动生成 JSON Schema

    # 五个生命周期钩子
    def on_create(self) -> None: pass
    def before_execute(self, **kwargs) -> ToolResult | None: pass
    @abstractmethod
    def execute(self, **kwargs) -> ToolResult: ...
    def after_execute(self, result: ToolResult) -> None: pass
    def close(self) -> None: pass

    def get_json_schema(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.args_schema.model_json_schema(),
        }
```

## 参数定义：用 Pydantic 替代 LangChain @tool / 手写 JSON Schema

每个工具文件内定义一个 `XxxArgs(BaseModel)`，工具类引用即可：

```python
class BashArgs(BaseModel):
    command: str = Field(description="The shell command to run")
    run_in_background: bool = Field(default=False, description="Run as background task")

class BashTool(BaseTool):
    name = "bash"
    description = "Run a shell command."
    args_schema = BashArgs

    def execute(self, command: str, run_in_background: bool = False) -> ToolResult:
        ...
```

Schema 由 `args_schema.model_json_schema()` 自动生成，开发者不需要碰 JSON。

不再依赖 `from langchain_core.tools import tool`。

## 工具文件统一模板

```python
# tools/xxx.py
from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult

class XxxArgs(BaseModel):
    param1: str = Field(description="...")

class XxxTool(BaseTool):
    name = "xxx"
    description = "..."
    args_schema = XxxArgs

    def execute(self, param1: str) -> ToolResult:
        try:
            ...
            return ToolResult.success(output)
        except SomeError as e:
            return ToolResult.fail(f"Error: {e}")
```

## ToolManager

```python
class ToolManager:
    """线程安全单例"""
    _instance = None

    def __new__(cls): ...              # 单例
    def __init__(self):
        self.tool_classes: dict[str, type[BaseTool]] = {}
        self._instances: dict[str, BaseTool] = {}

    def _auto_discover(self):           # 扫描 __all__，收集 BaseTool 子类
    def create_tool(self, name) -> BaseTool:  # 懒实例化，调用 on_create()
    def get_tool_schema(self, name) -> dict:  # 从 args_schema 生成
    def get_all_schemas(self) -> list[dict]:  # 所有 PRE_PROCESS 工具 schema
    def close_all(self):                      # 逐个 close()
```

## Agent Loop 改造

### 改动点

| 文件 | 改动 |
|---|---|
| `main.py` | `from tools import ToolManager` 替代 `TOOL_HANDLERS`；`output` (str) → `result` (ToolResult) |
| `utils/utils.py` | `execute_tool()` 返回 `ToolResult` 而非 `str` |
| `subagent.py` | 工具调用适配 `ToolResult` |
| `tools.py` | 删除，改为 `tools/__init__.py` |

### 调用示例

```python
result: ToolResult = execute_tool(block, tool_manager)

if result.ext_data.get("truncated"):
    hint = f"[Output truncated: {result.ext_data['output_lines']}/{result.ext_data['total_lines']} lines]"
    content = hint + "\n" + str(result.result)
else:
    content = str(result.result)

results.append({"type": "tool_result", "tool_use_id": block.id, "content": content})
trigger_hooks("PostToolUse", block, result)  # hook 收到 ToolResult 对象
```

### 向后兼容

`tools/__init__.py` 保留 `TOOLS` 列表和 `TOOL_HANDLERS` 字典，内部走 ToolManager，旧代码（subagent 等）渐进迁移。

## 辅助设施

### 输出截断 (`tools/utils.py`)

```python
def truncate_head(text: str, max_lines=2000, max_bytes=50000) -> tuple[str, dict]:
    """保留开头，用于 read/glob/grep。返回 (截断文本, 元数据)"""

def truncate_tail(text: str, max_lines=2000, max_bytes=50000) -> tuple[str, dict]:
    """保留末尾，用于 bash。返回 (截断文本, 元数据)"""
```

### 进度回调

```python
class BaseTool:
    def report_progress(self, message: str):
        """长任务在执行中打印进度。子类可覆盖。"""
```

## 生命周期调用顺序

```
agent loop                            ToolManager                          BaseTool
    │                                      │                                  │
    ├─ create_tool("bash") ────────────────►                                  │
    │                                      ├─ BashTool() ────────────────────►
    │                                      │                                  ├─ on_create()
    │                                      │◄─ instance ─────────────────────┤
    │◄─ tool ──────────────────────────────┤                                  │
    │                                      │                                  │
    ├─ tool.before_execute(**args) ────────┼─────────────────────────────────►
    │                                      │                                  │ return None (continue)
    │                                      │                                  │
    ├─ tool.execute(**args) ───────────────┼─────────────────────────────────►
    │                                      │                                  │ return ToolResult
    │                                      │                                  │
    ├─ tool.after_execute(result) ─────────┼─────────────────────────────────►
    │                                      │                                  │ (truncate, log, etc.)
    │                                      │                                  │
    │ ... (agent loop exits) ...           │                                  │
    │                                      │                                  │
    ├─ close_all() ────────────────────────►                                  │
    │                                      ├─ tool.close() ──────────────────►
```

## 不改动

- 所有现有工具的**内部逻辑**原封不动搬移（只换包装方式）
- 工具的 `name` 不变
- `safe_path()` 保留，移到 `tools/utils.py`
- `_SUB_TOOL_NAMES` 保留，在 config.py 中
- `CURRENT_TODOS` 全局状态保留
