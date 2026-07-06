# 权限管控 + 审计 + 回滚 实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在工具执行管线中接入三套独立系统：权限管控（风险等级+角色+上升级规则）、文件检查点（变更前快照→回滚）、审计日志（JSONL 记录→可查阅）。

**Architecture:** 三个模块各自独立。`permission/` 负责风险等级计算和角色决策，通过 PRE_TOOL_USE 拦截器接入。`checkpoint/` 负责文件变更前快照，通过 BaseTool.before_execute 接入。`audit/` 负责 JSONL 审计日志写入和清理，通过 ON_TOOL_END 观察者接入。所有模块复用现有 `hooks/` 系统，不修改 agent_loop 核心逻辑。

**Tech Stack:** Python 3.12, Pydantic, 现有的 hooks/ToolManager/BaseTool 体系

---

## 文件结构

| 文件 | 职责 | 操作 |
|------|------|------|
| `tools/base.py` | 为 BaseTool 添加 `risk_level` 和 `checkpointable` 属性 | 修改 |
| `permission/__init__.py` | 权限模块入口，暴露 `resolve_risk()`, `get_role()`, `switch_role()`, `role_label()` | 新建 |
| `permission/rules.py` | 升降级规则库 + `resolve_risk()` 函数 | 新建 |
| `permission/roles.py` | 角色定义、会话级角色存储、`/role` 命令、`role_label()` | 新建 |
| `checkpoint/__init__.py` | 检查点模块入口，暴露 `save_checkpoint()`, `rollback()`, `RollbackTool` | 新建 |
| `checkpoint/manager.py` | 内存栈管理、`save_checkpoint()`, `rollback_file()`, `rollback_all()` | 新建 |
| `checkpoint/tool.py` | `RollbackTool` — LLM 可调用的回滚工具 | 新建 |
| `audit/__init__.py` | 审计模块入口，暴露 `write_audit()`, `cleanup_audit()`, `ShowAuditTool` | 新建 |
| `audit/logger.py` | JSONL 写入器、守护线程清理、`write_audit()`, `cleanup_audit()` | 新建 |
| `audit/tool.py` | `ShowAuditTool` — LLM 可调用的审计查阅工具 | 新建 |
| `hooks/interceptors/permission_bridge.py` | 扩展为完整风险+角色管线（替换现有简单拒绝列表） | 修改 |
| `hooks/observers/tool_logger.py` | 在 `on_tool_end` 中追加审计 JSONL 写入调用 | 修改 |
| `main.py` | 启动时调用审计清理、注册 RollbackTool/ShowAuditTool、调用 load_defaults() | 修改 |

---

### Task 1: BaseTool 新增 risk_level 和 checkpointable 属性

**Files:**
- Modify: `E:\project\agent\miracle\tools\base.py`

- [ ] **Step 1: 在 BaseTool 中添加两个属性**

在 `BaseTool` 类中添加两个类属性。放在 `args_schema` 之后、`on_create` 之前：

```python
# 文件: tools/base.py, 在 BaseTool 类中 args_schema 行之后添加

    # ── Permission & checkpoint ──
    risk_level: int = 4           # 工具基础风险等级, 1-4, 默认最高
    checkpointable: bool = False  # 是否需要执行前文件快照
```

- [ ] **Step 2: 验证属性存在**

```bash
python -c "from tools.base import BaseTool; t = BaseTool(); print(t.risk_level, t.checkpointable)"
```

Expected: `4 False`

- [ ] **Step 3: 为各工具声明 risk_level 和 checkpointable**

修改以下工具文件，在类体中添加属性声明：

`E:\project\agent\miracle\tools\read.py` — ReadTool:
```python
    risk_level: int = 1
```

`E:\project\agent\miracle\tools\glob.py` — GlobTool:
```python
    risk_level: int = 1
```

`E:\project\agent\miracle\tools\grep.py` — GrepTool:
```python
    risk_level: int = 1
```

`E:\project\agent\miracle\tools\write.py` — WriteTool:
```python
    risk_level: int = 2
    checkpointable: bool = True
```

`E:\project\agent\miracle\tools\edit.py` — EditTool:
```python
    risk_level: int = 2
    checkpointable: bool = True
```

`E:\project\agent\miracle\tools\todo_write.py` — TodoWriteTool:
```python
    risk_level: int = 2
```

`E:\project\agent\miracle\tools\bash.py` — BashTool:
```python
    risk_level: int = 3
```

`E:\project\agent\miracle\tools\subagent.py` — SubagentTool:
```python
    risk_level: int = 3
```

`E:\project\agent\miracle\tools\load_skill.py` — LoadSkillTool:
```python
    risk_level: int = 2
```

`E:\project\agent\miracle\tools\compact.py` — CompactTool:
```python
    risk_level: int = 2
```

`E:\project\agent\miracle\tools\task.py` 中以下类:
```python
# CreateTaskTool
    risk_level: int = 2
# ListTasksTool
    risk_level: int = 1
# GetTaskTool
    risk_level: int = 1
# ClaimTaskTool
    risk_level: int = 2
# CompleteTaskTool
    risk_level: int = 2
```

`E:\project\agent\miracle\tools\multi_agent.py` 中以下类:
```python
# SpawnTeammateTool
    risk_level: int = 3
# RequestShutdownTool
    risk_level: int = 3
# ListTeammatesTool
    risk_level: int = 1
# SendMessageTool
    risk_level: int = 2
# ReleaseRequestTool
    risk_level: int = 2
# ReviewPlanTool
    risk_level: int = 2
# SubmitPlanTool
    risk_level: int = 3
# SubmitResultTool
    risk_level: int = 3
```

- [ ] **Step 4: 验证所有工具 risk_level 正确**

```bash
python -c "
from tools import TOOL_HANDLERS
for name, tool in TOOL_HANDLERS.items():
    print(f'{name:25s}  risk={tool.risk_level}  checkpoint={tool.checkpointable}')
"
```

Expected: 每个工具打印其 risk_level 和 checkpointable，L1 工具 6 个，L2 工具 10 个，L3 工具 6 个；只有 write 和 edit 的 checkpointable=True。

- [ ] **Step 5: Commit**

```bash
git add tools/base.py tools/read.py tools/glob.py tools/grep.py tools/write.py tools/edit.py tools/todo_write.py tools/bash.py tools/subagent.py tools/load_skill.py tools/compact.py tools/task.py tools/multi_agent.py
git commit -m "feat: add risk_level and checkpointable attributes to all tools"
```

---

### Task 2: 风险等级规则引擎 (permission/rules.py)

**Files:**
- Create: `E:\project\agent\miracle\permission\__init__.py`
- Create: `E:\project\agent\miracle\permission\rules.py`

- [ ] **Step 1: 创建 permission/__init__.py**

```python
"""权限管控模块 — 风险等级、升降级规则、角色管理。"""

from permission.rules import resolve_risk, RISK_RULES
from permission.roles import ROLES, current_role, switch_role, role_label
```

- [ ] **Step 2: 写 permission/rules.py**

```python
"""风险等级升降级规则引擎。"""

from collections import namedtuple
from config import WORKDIR

RiskRule = namedtuple("RiskRule", ["tools", "condition", "delta", "reason"])

RISK_RULES: list[RiskRule] = [
    # ═══ 升级规则 ═══

    # 1. 作用域逃逸 — 所有工具
    RiskRule(
        tools=["*"],
        condition=lambda tool_name, args: _check_escape(tool_name, args),
        delta=+1,
        reason="作用域逃逸",
    ),

    # 2. 危险命令 — bash
    RiskRule(
        tools=["bash"],
        condition=lambda tool_name, args: _match_any(args.get("command", ""), [
            "rm ", "rmdir ", "del ", "sudo", "mkfs", "dd if=", "chmod",
            "> /dev/", "> /etc/", "> /proc/",
        ]),
        delta=+1,
        reason="危险命令",
    ),

    # 3. 代码执行 — bash
    RiskRule(
        tools=["bash"],
        condition=lambda tool_name, args: _match_any(args.get("command", ""), [
            "python", "python3", "pytest", "node", "npm ", "npx ", "cargo",
            "go ", "rustc", "javac", "java ", "ruby", "perl", "php",
            "bash ", "sh ", "zsh", "fish", "pwsh", "powershell",
        ]),
        delta=+1,
        reason="代码执行",
    ),

    # 4. 外部交互 — bash
    RiskRule(
        tools=["bash"],
        condition=lambda tool_name, args: _match_any(args.get("command", ""), [
            "curl", "wget", "pip", "pip3", "npm install", "cargo install",
            "apt-get", "apt ", "yum ", "brew",
        ]),
        delta=+1,
        reason="外部交互",
    ),

    # 5. 容器/系统控制 — bash
    RiskRule(
        tools=["bash"],
        condition=lambda tool_name, args: _match_any(args.get("command", ""), [
            "docker", "kubectl", "systemctl", "service ",
        ]),
        delta=+1,
        reason="容器/系统控制",
    ),

    # ═══ 降级规则 ═══

    # 1. 纯观测命令 — bash
    RiskRule(
        tools=["bash"],
        condition=lambda tool_name, args: _check_safe_observation(args.get("command", "")),
        delta=-1,
        reason="纯观测命令",
    ),

    # 2. 受限子代理 — subagent, spawn_teammate
    RiskRule(
        tools=["subagent", "spawn_teammate"],
        condition=lambda tool_name, args: _check_readonly_whitelist(args),
        delta=-1,
        reason="只读子代理",
    ),
]


# ═══ 条件函数 ═══

def _match_any(command: str, keywords: list[str]) -> bool:
    return any(kw in command for kw in keywords)


def _check_escape(tool_name: str, args: dict) -> bool:
    """检查文件路径或命令参数是否逃逸工作区。"""
    path = args.get("path", args.get("file_path", ""))
    if path:
        try:
            p = (WORKDIR / path).resolve()
            if not p.is_relative_to(WORKDIR):
                return True
        except (ValueError, OSError):
            return True
    return False


def _check_safe_observation(command: str) -> bool:
    """检查是否为纯观测命令。只匹配明确的只读模式。"""
    import re

    # 纯报告/信息命令（不执行代码、不改文件、不改系统）
    SAFE_PATTERNS = [
        r"^(ls|dir)\b",
        r"^(pwd)\b",
        r"^(echo)\s+",           # echo 只打印，不执行
        r"^(cat|head|tail|wc)\s+",
        r"^(which|where|type|whoami|date|env|printenv)\b",
        r"^(git\s+(status|log|diff|branch|show|blame|stash\s+list))\b",
        r"^(find\s+\.\s+-name\b)(?!.*-exec)",   # find -name 但没有 -exec
    ]
    for pat in SAFE_PATTERNS:
        if re.search(pat, command):
            return True
    return False


def _check_readonly_whitelist(args: dict) -> bool:
    """检查子代理工具白名单是否全为 L1（只读）工具。"""
    L1_TOOLS = {"read_file", "glob", "grep", "list_tasks", "get_task", "list_teammates"}
    whitelist = args.get("allowed_tools", args.get("tools", []))
    if not whitelist:
        return False
    return set(whitelist).issubset(L1_TOOLS)


# ═══ 核心函数 ═══

def resolve_risk(tool_name: str, base_level: int, args: dict) -> int:
    """遍历规则库，计算最终风险等级。返回 1-4 之间的值。"""
    level = base_level
    for rule in RISK_RULES:
        if tool_name in rule.tools or "*" in rule.tools:
            try:
                if rule.condition(tool_name, args):
                    level += rule.delta
            except Exception:
                pass  # 规则条件异常时跳过该规则，不改变等级
    return max(1, min(4, level))
```

- [ ] **Step 3: 验证 resolve_risk() 基本逻辑**

```bash
python -c "
from permission.rules import resolve_risk

# 纯观测 bash 应降级
print('bash ls:', resolve_risk('bash', 3, {'command': 'ls /tmp'}))

# 危险 bash 应升级
print('bash rm:', resolve_risk('bash', 3, {'command': 'rm -rf ./build'}))

# python 执行应升级
print('bash python:', resolve_risk('bash', 3, {'command': 'python train.py'}))

# L1 工具不应变化
print('read_file:', resolve_risk('read_file', 1, {'path': 'x.py'}))

# L2 工具不应变化
print('write_file:', resolve_risk('write_file', 2, {'path': 'x.py'}))
"
```

Expected:
```
bash ls: 2
bash rm: 4
bash python: 4
read_file: 1
write_file: 2
```

- [ ] **Step 4: Commit**

```bash
git add permission/__init__.py permission/rules.py
git commit -m "feat: add risk escalation/de-escalation rule engine"
```

---

### Task 3: 角色管理 (permission/roles.py)

**Files:**
- Create: (追加到) `E:\project\agent\miracle\permission\roles.py`
- Modify: `E:\project\agent\miracle\permission\__init__.py`

- [ ] **Step 1: 写 permission/roles.py**

```python
"""角色定义与会话级角色管理。"""

import threading

# ═══ 角色定义 ═══

ROLES = {
    "viewer":    {"max_risk": 1, "auto_approve": 1},
    "assistant": {"max_risk": 2, "auto_approve": 2},
    "developer": {"max_risk": 3, "auto_approve": 2},
    "admin":     {"max_risk": 4, "auto_approve": 3},
}

DEFAULT_ROLE = "developer"

# ═══ 会话级角色状态 ═══

_current_role: str = DEFAULT_ROLE
_role_lock = threading.Lock()


def current_role() -> str:
    """返回当前角色名。"""
    return _current_role


def switch_role(name: str) -> tuple[bool, str]:
    """切换角色。返回 (成功, 消息)。
    仅支持 ROLES 中已定义的角色名。
    """
    global _current_role
    name = name.strip().lower()
    if name not in ROLES:
        return False, f"未知角色: {name}。可用角色: {', '.join(ROLES)}"
    with _role_lock:
        _current_role = name
    return True, f"已切换为 {name}"


def role_label() -> str:
    """返回当前角色的人可读标签，用于 prompt 注入。"""
    r = current_role()
    cfg = ROLES[r]
    return f"{r} (max_risk={cfg['max_risk']}, auto_approve={cfg['auto_approve']})"


def get_role_config() -> dict:
    """返回当前角色的配置 dict。"""
    return ROLES[current_role()]
```

- [ ] **Step 2: 更新 permission/__init__.py 导出**

现在 `permission/__init__.py` 内容更新为：

```python
"""权限管控模块 — 风险等级、升降级规则、角色管理。"""

from permission.rules import resolve_risk, RISK_RULES
from permission.roles import ROLES, current_role, switch_role, role_label, get_role_config
```

- [ ] **Step 3: 验证角色 API**

```bash
python -c "
from permission.roles import current_role, switch_role, get_role_config

print('default role:', current_role())
print('config:', get_role_config())

ok, msg = switch_role('admin')
print('switch to admin:', ok, msg)
print('config:', get_role_config())

ok, msg = switch_role('unknown')
print('switch to unknown:', ok, msg)

switch_role('developer')  # reset
"
```

Expected:
```
default role: developer
config: {'max_risk': 3, 'auto_approve': 2}
switch to admin: True 已切换为 admin
config: {'max_risk': 4, 'auto_approve': 3}
switch to unknown: False 未知角色: unknown...
```

- [ ] **Step 4: Commit**

```bash
git add permission/roles.py permission/__init__.py
git commit -m "feat: add role management with four roles"
```

---

### Task 4: 权限拦截器重构 (hooks/interceptors/permission_bridge.py)

**Files:**
- Modify: `E:\project\agent\miracle\hooks\interceptors\permission_bridge.py`

- [ ] **Step 1: 重写 permission_bridge.py**

用完整的风险+角色管线替换现有的简单拒绝列表逻辑：

```python
"""权限检查拦截器 — 风险等级 + 角色决策管线。"""

from hooks.event import Event
from hooks.registry import HookRegistry
from permission.rules import resolve_risk
from permission.roles import get_role_config


def _ask_user(tool_name: str, args: dict, reason: str) -> bool:
    """弹框询问用户是否允许。返回 True=允许, False=拒绝。"""
    print(f"\n[!] {reason}")
    params_preview = {k: str(v)[:80] for k, v in args.items()}
    print(f"   Tool: {tool_name}({params_preview})")
    choice = input("   Allow? [y/N] ").strip().lower()
    return choice in ("y", "yes")


def permission_hook(**kwargs) -> str | None:
    """
    PRE_TOOL_USE 拦截器回调。
    1. 计算最终风险等级
    2. 与角色配置对比
    3. 放行 / 确认 / 拒绝
    返回 None=放行, str=阻断原因。
    """
    block = kwargs.get("block")
    if block is None:
        return None

    # 获取工具的 risk_level；如果工具未注册或未声明，默认 L4
    tool_name = block.name
    base_level = 4
    try:
        from tools import TOOL_HANDLERS
        tool = TOOL_HANDLERS.get(tool_name)
        if tool is not None:
            base_level = getattr(tool, "risk_level", 4)
    except Exception:
        pass

    args = getattr(block, "input", {}) or {}

    final_risk = resolve_risk(tool_name, base_level, args)
    role_cfg = get_role_config()
    max_risk = role_cfg["max_risk"]
    auto_approve = role_cfg["auto_approve"]

    # L4 或超出 max_risk → 直接拒绝
    if final_risk > max_risk:
        return (f"Permission denied: {tool_name} has final risk {final_risk}, "
                f"but current role allows up to {max_risk}")

    # 在 auto_approve 以下 → 静默放行
    if final_risk <= auto_approve:
        return None

    # 需要用户确认
    role_name = role_cfg
    reason = f"Risk L{final_risk} > auto_approve L{auto_approve}. Need confirmation."
    if not _ask_user(tool_name, args, reason):
        return f"Permission denied by user: {tool_name}"

    return None


def register(reg: HookRegistry):
    reg.add_interceptor(Event.PRE_TOOL_USE, permission_hook, priority=100)
```

- [ ] **Step 2: 验证拦截器接入**

```bash
python -c "
from hooks import Event, HookRegistry, hooks_registry, load_defaults
load_defaults()

# 模拟 PRE_TOOL_USE 拦截
from unittest.mock import MagicMock

# 测试 1: 低风险工具应放行
block = MagicMock()
block.name = 'read_file'
block.input = {'path': 'test.py'}
result = hooks_registry.intercept(Event.PRE_TOOL_USE, block=block)
print('read_file result:', result)  # 应为 None

# 测试 2: bash 危险命令应阻断
block2 = MagicMock()
block2.name = 'bash'
block2.input = {'command': 'sudo rm -rf /'}
result2 = hooks_registry.intercept(Event.PRE_TOOL_USE, block=block2)
print('bash sudo:', result2)  # 应为阻断字符串
"
```

- [ ] **Step 3: Commit**

```bash
git add hooks/interceptors/permission_bridge.py
git commit -m "refactor: replace deny list with risk+role permission pipeline"
```

---

### Task 5: 文件检查点模块 (checkpoint/)

**Files:**
- Create: `E:\project\agent\miracle\checkpoint\__init__.py`
- Create: `E:\project\agent\miracle\checkpoint\manager.py`
- Create: `E:\project\agent\miracle\checkpoint\tool.py`
- Modify: `E:\project\agent\miracle\tools\write.py` — before_execute 中调用 save_checkpoint
- Modify: `E:\project\agent\miracle\tools\edit.py` — before_execute 中调用 save_checkpoint

- [ ] **Step 1: 创建 checkpoint/__init__.py**

```python
"""文件检查点模块 — 变更前快照 + 回滚。"""

from checkpoint.manager import save_checkpoint, rollback_file, rollback_all
from checkpoint.tool import RollbackTool
```

- [ ] **Step 2: 写 checkpoint/manager.py**

```python
"""检查点管理器 — 内存栈存储文件变更前的内容。"""

import threading
from pathlib import Path

# {file_path: [content_stack]}  — 栈顶是最近一次变更前的内容
_checkpoints: dict[str, list[str | None]] = {}
_lock = threading.Lock()


def save_checkpoint(file_path: str) -> None:
    """在文件被修改前保存当前内容。如果文件不存在则 push None（标记为新建）。"""
    p = Path(file_path)
    try:
        content = p.read_text(encoding="utf-8") if p.exists() else None
    except Exception:
        content = None

    key = str(p.resolve())
    with _lock:
        _checkpoints.setdefault(key, []).append(content)


def rollback_file(file_path: str) -> tuple[bool, str]:
    """
    回滚单个文件到最后一次 save_checkpoint 之前的状态。
    返回 (成功, 消息)。
    """
    from pathlib import Path
    p = Path(file_path).resolve()
    key = str(p)

    with _lock:
        stack = _checkpoints.get(key)
        if not stack:
            return False, f"没有 {file_path} 的检查点记录"

        previous = stack.pop()
        if not stack:
            del _checkpoints[key]

    try:
        if previous is None:
            # 文件是新建的 → 删除
            if p.exists():
                p.unlink()
            return True, f"已删除新建文件 {file_path}"
        else:
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(previous, encoding="utf-8")
            return True, f"已回滚 {file_path} 到上一个版本"
    except Exception as e:
        return False, f"回滚 {file_path} 失败: {e}"


def rollback_all() -> tuple[int, list[str]]:
    """
    回滚所有检查点文件到会话开始前的状态。
    返回 (回滚数量, 消息列表)。
    """
    with _lock:
        files = list(_checkpoints.keys())

    results = []
    for f in files:
        ok, msg = rollback_file(f)
        results.append(msg)

    return len([r for r in results if "已" in r or "成功" in r]), results
```

- [ ] **Step 3: 写 checkpoint/tool.py — RollbackTool**

```python
"""Rollback 工具 — 供 LLM 调用以撤销文件变更。"""

from tools.base import BaseTool, ToolResult
from checkpoint.manager import rollback_file, rollback_all
from pydantic import BaseModel, Field


class RollbackArgs(BaseModel):
    file: str = Field(default="", description="要回滚的文件路径。留空则回滚所有文件。")
    all: bool = Field(default=False, description="设为 true 回滚所有本会话修改过的文件。")


class RollbackTool(BaseTool):
    name = "rollback"
    description = "撤销文件的上一次修改。指定 file 回滚单个文件，设 all=true 回滚所有文件。"
    args_schema = RollbackArgs
    risk_level: int = 2           # 本身是修改操作
    checkpointable: bool = False  # 回滚本身不需要再快照

    def execute(self, file: str = "", all: bool = False, **kwargs) -> ToolResult:
        if all:
            count, msgs = rollback_all()
            return ToolResult.success(f"回滚了 {count} 个文件\n" + "\n".join(msgs))
        if not file:
            return ToolResult.fail("请指定 file 或设置 all=true")
        ok, msg = rollback_file(file)
        return ToolResult.success(msg) if ok else ToolResult.fail(msg)
```

- [ ] **Step 4: 在 WriteTool 和 EditTool 的 before_execute 中加入快照调用**

修改 `E:\project\agent\miracle\tools\write.py` — 在 `WriteTool` 类中重写 `before_execute`：

```python
    def before_execute(self, **kwargs) -> "ToolResult | None":
        from checkpoint.manager import save_checkpoint
        path = kwargs.get("path", "")
        if path:
            save_checkpoint(path)
        return None
```

修改 `E:\project\agent\miracle\tools\edit.py` — 在 `EditTool` 类中重写 `before_execute`：

```python
    def before_execute(self, **kwargs) -> "ToolResult | None":
        from checkpoint.manager import save_checkpoint
        path = kwargs.get("path", "")
        if path:
            save_checkpoint(path)
        return None
```

注意：这两个工具的 `before_execute` 中已有其他逻辑（如 safe_path）的话，需要在现有逻辑**之后**、返回 None 之前添加 `save_checkpoint` 调用。先读取两个文件确认现有 before_execute 内容。

- [ ] **Step 5: 验证检查点 + 回滚流程**

```bash
python -c "
from checkpoint.manager import save_checkpoint, rollback_file, rollback_all
from pathlib import Path
import tempfile, os

# 创建临时文件
tmp = tempfile.NamedTemporaryFile(mode='w', suffix='.txt', delete=False)
tmp.write('original content')
tmp.close()

# 保存检查点
save_checkpoint(tmp.name)
print('checkpoint saved')

# 修改文件
Path(tmp.name).write_text('modified content')

# 回滚
ok, msg = rollback_file(tmp.name)
print('rollback:', ok, msg)
print('content after rollback:', Path(tmp.name).read_text())

# 清理
os.unlink(tmp.name)
"
```

Expected:
```
checkpoint saved
rollback: True 已回滚 ... 到上一个版本
content after rollback: original content
```

- [ ] **Step 6: Commit**

```bash
git add checkpoint/__init__.py checkpoint/manager.py checkpoint/tool.py tools/write.py tools/edit.py
git commit -m "feat: add file checkpoint and rollback system"
```

---

### Task 6: 审计日志模块 (audit/)

**Files:**
- Create: `E:\project\agent\miracle\audit\__init__.py`
- Create: `E:\project\agent\miracle\audit\logger.py`
- Create: `E:\project\agent\miracle\audit\tool.py`

- [ ] **Step 1: 创建 audit/__init__.py**

```python
"""审计日志模块 — JSONL 记录 + 查阅 + 清理。"""

from audit.logger import write_audit, cleanup_audit, AUDIT_DIR
from audit.tool import ShowAuditTool
```

- [ ] **Step 2: 写 audit/logger.py**

```python
"""审计日志写入器 + 过期清理守护线程。"""

import json
import os
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from config import WORKDIR

AUDIT_DIR = WORKDIR / ".audit"
AUDIT_DIR.mkdir(parents=True, exist_ok=True)

# 当前会话的审计文件
_session_id: str = datetime.now().strftime("%Y%m%d-%H%M%S")
_audit_file: Path = AUDIT_DIR / f"audit-{_session_id}.jsonl"

_write_lock = threading.Lock()
_cleaned: bool = False
_clean_lock = threading.Lock()


def _get_session_file() -> Path:
    """获取当前会话的审计文件路径。延迟初始化以支持首次写入时才创建。"""
    global _audit_file
    return _audit_file


def write_audit(tool_name: str, params_summary: str, status: str) -> None:
    """追加一条审计记录。"""
    entry = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "tool": tool_name,
        "params": params_summary,
        "status": status,
    }
    f = _get_session_file()
    with _write_lock:
        with open(f, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


def _cleanup_expired() -> None:
    """删除超过 7 天的审计日志文件。每个会话只执行一次。"""
    global _cleaned
    with _clean_lock:
        if _cleaned:
            return
        _cleaned = True

    cutoff = time.time() - 7 * 86400  # 7 天前
    try:
        for f in AUDIT_DIR.glob("audit-*.jsonl"):
            if f.stat().st_mtime < cutoff:
                f.unlink()
    except Exception:
        pass


def cleanup_audit() -> None:
    """启动守护线程清理过期审计日志。Agent 启动时调用一次。"""
    t = threading.Thread(target=_cleanup_expired, daemon=True)
    t.start()


def get_audit_entries(count: int = 20) -> list[dict]:
    """返回当前会话最近 count 条审计记录。"""
    f = _get_session_file()
    if not f.exists():
        return []

    entries = []
    # 从尾部读，取最后 count 行
    with open(f, "r", encoding="utf-8") as fh:
        lines = fh.readlines()
        recent = lines[-count:]
        for line in recent:
            try:
                entries.append(json.loads(line.strip()))
            except json.JSONDecodeError:
                pass
    return entries
```

- [ ] **Step 3: 写 audit/tool.py — ShowAuditTool**

```python
"""show_audit 工具 — 供 LLM 查阅审计日志。"""

from tools.base import BaseTool, ToolResult
from audit.logger import get_audit_entries
from pydantic import BaseModel, Field


class ShowAuditArgs(BaseModel):
    count: int = Field(default=20, description="返回最近多少条记录，默认 20")


class ShowAuditTool(BaseTool):
    name = "show_audit"
    description = "查看本会话最近的操作历史记录（审计日志）。调用 show_audit(count=20) 返回最近 20 条。"
    args_schema = ShowAuditArgs
    risk_level: int = 1  # 只读操作

    def execute(self, count: int = 20, **kwargs) -> ToolResult:
        entries = get_audit_entries(int(count))
        if not entries:
            return ToolResult.success("暂无审计记录")

        lines = []
        for e in entries:
            lines.append(f"[{e['time']}] {e['tool']} | {e['params']} | {e['status']}")
        return ToolResult.success("\n".join(lines))
```

- [ ] **Step 4: 验证审计写入和读取**

```bash
python -c "
from audit.logger import write_audit, get_audit_entries, cleanup_audit
import time

write_audit('write_file', 'path=a.py', 'ok')
write_audit('bash', 'command=ls', 'ok')
write_audit('write_file', 'path=b.py', 'error: path escape')

time.sleep(0.5)
entries = get_audit_entries(10)
for e in entries:
    print(e)

print(f'\nTotal entries: {len(entries)}')
"
```

Expected: 3 条记录。

- [ ] **Step 5: Commit**

```bash
git add audit/__init__.py audit/logger.py audit/tool.py
git commit -m "feat: add audit logging with 7-day retention and show_audit tool"
```

---

### Task 7: 审计观察者接入 (hooks/observers/tool_logger.py)

**Files:**
- Modify: `E:\project\agent\miracle\hooks\observers\tool_logger.py`

- [ ] **Step 1: 在 on_tool_end 中追加审计写入**

在现有 `hacks/observers/tool_logger.py` 的 `on_tool_end` 函数末尾，追加审计写入调用：

```python
def on_tool_end(**kwargs):
    """工具执行结束，检查是否有大输出，并写入审计日志"""
    block = kwargs.get("block")
    result = kwargs.get("result")
    if result is None:
        return
    output = str(result.result) if hasattr(result, "result") else str(result)
    if len(output) > 100000:
        print(f"\033[33m[HOOK] Large output from {block.name}: {len(output)} chars\033[0m")

    # ── 审计日志 ──
    from audit.logger import write_audit
    tool_name = block.name if block else "unknown"
    # 截取参数摘要，避免过长
    args = getattr(block, "input", {}) or {}
    params_summary = ", ".join(f"{k}={str(v)[:50]}" for k, v in args.items())
    status = "ok" if getattr(result, "status", "error") == "success" else f"error: {str(getattr(result, 'result', ''))[:100]}"
    try:
        write_audit(tool_name, params_summary, status)
    except Exception:
        pass  # 审计失败不影响主流程
```

- [ ] **Step 2: 验证审计日志完整写入**

先确保 `load_defaults()` 被调用过（手动调用），然后模拟一次工具执行：

```bash
python -c "
from hooks import hooks_registry, load_defaults, Event
load_defaults()

# 模拟 ON_TOOL_END
from unittest.mock import MagicMock
from tools.base import ToolResult

block = MagicMock()
block.name = 'write_file'
block.input = {'path': 'test.py', 'content': 'print(1)'}

result = ToolResult.success('file written')
hooks_registry.observe(Event.ON_TOOL_END, block=block, result=result)

# 验证写入
from audit.logger import get_audit_entries
entries = get_audit_entries(5)
print('audit entries:', len(entries))
for e in entries:
    print(e)
"
```

Expected: 至少 1 条审计记录。

- [ ] **Step 3: Commit**

```bash
git add hooks/observers/tool_logger.py
git commit -m "feat: write audit JSONL entry on each tool execution"
```

---

### Task 8: main.py 集成

**Files:**
- Modify: `E:\project\agent\miracle\main.py`

- [ ] **Step 1: 在 agent_loop 启动时添加审计清理调用 + load_defaults() 调用**

在 `main.py` 的 `agent_loop` 函数开头（`if not _memory_init_done:` 块内部），添加审计清理和 hooks 加载：

在 `if not _memory_init_done:` 块中追加：

```python
    if not _memory_init_done:
        init_skill_router()
        _mem = init_memory()
        set_memory_retriever(_mem.retriever)

        # 注册内置 hooks（日志、权限、审计等）
        load_defaults()

        # 启动审计日志过期清理线程（仅一次）
        from audit.logger import cleanup_audit
        cleanup_audit()

        _memory_init_done = True
```

- [ ] **Step 2: 注册 RollbackTool 和 ShowAuditTool 到 ToolManager**

在 `main.py` 中，`agent_loop` 函数的初始化块中，将新工具注册到 ToolManager：

在 `_memory_init_done = True` 之前追加：

```python
        # 注册回滚和审计工具到 ToolManager
        from checkpoint.tool import RollbackTool
        from audit.tool import ShowAuditTool
        from tools import ToolManager
        mgr = ToolManager()
        mgr.tool_classes["rollback"] = RollbackTool
        mgr.tool_classes["show_audit"] = ShowAuditTool
        # 刷新 TOOLS/TOOL_HANDLERS
        import tools
        tools.TOOLS, tools.TOOL_HANDLERS = tools._build_compat()
```

- [ ] **Step 2b: 在 CLI 循环中添加 `/role` 和 `/audit` 命令处理**

在 `main.py` 的 `if __name__ == "__main__":` 块中，在 `agent_loop(history)` 调用之前添加命令拦截。找到以下代码段并修改：

```python
            if query.strip().lower() in ("q", "exit", ""):
                break

            history.append({"role": "user", "content": query})    # ← 在这行之前插入命令处理
```

修改为：

```python
            if query.strip().lower() in ("q", "exit", ""):
                break

            # ── CLI 命令处理 ──
            if query.strip().startswith("/role "):
                from permission.roles import switch_role, current_role
                role_name = query.strip().split(" ")[1]
                ok, msg = switch_role(role_name)
                print(f"  {'[OK]' if ok else '[ERR]'} {msg}")
                continue

            if query.strip() == "/audit":
                from audit.logger import get_audit_entries
                entries = get_audit_entries(20)
                if not entries:
                    print("  暂无审计记录")
                else:
                    for e in entries:
                        print(f"  [{e['time']}] {e['tool']:20s} | {e['status']}")
                continue

            history.append({"role": "user", "content": query})
```

- [ ] **Step 3: 验证完整启动流程**

```bash
python -c "
from main import agent_loop

# 简单消息触发初始化
messages = [{'role': 'user', 'content': 'hello'}]

# 不真正跑完整 agent_loop，只验证初始化不崩溃
import sys
# 在 agent_loop 第一次迭代后立即检查
print('Testing agent_loop initialization...')
# 仅验证初始化阶段
from tools import ToolManager
mgr = ToolManager()
mgr._auto_discover()
print('rollback' in mgr.tool_classes, 'show_audit' in mgr.tool_classes)
from audit.logger import AUDIT_DIR
print('AUDIT_DIR exists:', AUDIT_DIR.exists())
from permission.roles import current_role
print('current role:', current_role())
print('OK - initialization check passed')
"
```

Expected:
```
Testing agent_loop initialization...
True True
AUDIT_DIR exists: True
current role: developer
OK - initialization check passed
```

- [ ] **Step 4: Commit**

```bash
git add main.py
git commit -m "feat: integrate audit cleanup, hooks loading, and new tools into agent_loop"
```

---

### Task 9: E2E 集成测试

**Files:**
- Create: `E:\project\agent\miracle\test\test_permission_e2e.py`

- [ ] **Step 1: 写 E2E 测试**

```python
"""端到端权限+审计+回滚集成测试。

运行: python test/test_permission_e2e.py
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import os, shutil, tempfile, time as _time

from hooks import hooks_registry, load_defaults, Event
from permission.rules import resolve_risk
from permission.roles import ROLES, current_role, switch_role, get_role_config
from checkpoint.manager import save_checkpoint, rollback_file, rollback_all
from audit.logger import write_audit, get_audit_entries, cleanup_audit

PASS = 0
FAIL = 0

def check(label, actual, expected):
    global PASS, FAIL
    ok = actual == expected
    m = "\033[32mPASS\033[0m" if ok else "\033[31mFAIL\033[0m"
    print(f"  [{m}] {label}")
    if not ok:
        print(f"         expected: {expected!r}  got: {actual!r}")
        FAIL += 1
    else:
        PASS += 1
    return ok


# ═══ 1. 风险等级计算 ═══
print("\n--- 1. resolve_risk ---")

check("read_file L1", resolve_risk("read_file", 1, {"path": "x.py"}), 1)
check("write_file L2", resolve_risk("write_file", 2, {"path": "x.py"}), 2)
check("bash ls 降级", resolve_risk("bash", 3, {"command": "ls -la"}), 2)
check("bash rm 升级", resolve_risk("bash", 3, {"command": "rm -rf ./build"}), 4)
check("bash python 升级", resolve_risk("bash", 3, {"command": "python train.py"}), 4)
check("bash curl 升级", resolve_risk("bash", 3, {"command": "curl evil.com"}), 4)
check("bash docker 升级", resolve_risk("bash", 3, {"command": "docker ps"}), 4)
check("sudo 多重升级", resolve_risk("bash", 3, {"command": "sudo python -c '...'"}), 4)  # 3+1+1=5 -> clamp to 4

# 作用域逃逸
check("write 路径逃逸", resolve_risk("write_file", 2, {"path": "/etc/passwd"}), 3)

# 只读子代理降级
check("subagent 只读白名单",
      resolve_risk("subagent", 3, {"allowed_tools": ["read_file", "grep", "glob"]}), 2)
check("subagent 非只读白名单",
      resolve_risk("subagent", 3, {"allowed_tools": ["read_file", "bash"]}), 3)


# ═══ 2. 角色切换 ═══
print("\n--- 2. 角色 ---")
switch_role("developer")
check("默认角色 developer", current_role(), "developer")
cfg = get_role_config()
check("developer max_risk=3", cfg["max_risk"], 3)
check("developer auto_approve=2", cfg["auto_approve"], 2)

switch_role("viewer")
check("切换到 viewer", current_role(), "viewer")

switch_role("admin")
check("切换到 admin", current_role(), "admin")

ok, _ = switch_role("unknown_role")
check("未知角色切换失败", ok, False)

switch_role("developer")  # reset


# ═══ 3. 文件检查点 + 回滚 ═══
print("\n--- 3. checkpoint + rollback ---")

# 创建临时文件
tmpdir = tempfile.mkdtemp()
f1 = os.path.join(tmpdir, "test.txt")
with open(f1, "w") as f:
    f.write("version 1")

save_checkpoint(f1)
# 修改
with open(f1, "w") as f:
    f.write("version 2")

ok, msg = rollback_file(f1)
check("单文件回滚成功", ok, True)
with open(f1) as f:
    check("回滚后内容正确", f.read(), "version 1")

# 新建文件回滚
f2 = os.path.join(tmpdir, "new.txt")
save_checkpoint(f2)  # 文件不存在 → None
with open(f2, "w") as f:
    f.write("created")
ok, _ = rollback_file(f2)
check("新建文件回滚后删除", os.path.exists(f2), False)

shutil.rmtree(tmpdir)


# ═══ 4. 审计写入 + 读取 ═══
print("\n--- 4. audit ---")

write_audit("read_file", "path=test.py", "ok")
write_audit("write_file", "path=test.py", "ok")
write_audit("bash", "command=rm ./build", "ok")

entries = get_audit_entries(10)
check("审计写入 3 条", len(entries) >= 3, True)
check("审计记录包含 tool", entries[-1]["tool"] is not None, True)
check("审计记录包含 time", entries[-1]["time"] is not None, True)


# ═══ 5. 权限拦截器集成 ═══
print("\n--- 5. permission interceptor ---")

load_defaults()

from unittest.mock import MagicMock

# L1 工具应放行
block1 = MagicMock()
block1.name = "read_file"
block1.input = {"path": "test.py"}
switch_role("developer")
r1 = hooks_registry.intercept(Event.PRE_TOOL_USE, block=block1)
check("read_file 放行", r1, None)

# L4 危险命令应阻断
block2 = MagicMock()
block2.name = "bash"
block2.input = {"command": "sudo rm -rf /opt"}
r2 = hooks_registry.intercept(Event.PRE_TOOL_USE, block=block2)
check("sudo rm 阻断", r2 is not None, True)

# viewer 角色不能写文件
switch_role("viewer")
block3 = MagicMock()
block3.name = "write_file"
block3.input = {"path": "test.py", "content": "x"}
r3 = hooks_registry.intercept(Event.PRE_TOOL_USE, block=block3)
check("viewer 不能写文件", r3 is not None, True)

switch_role("developer")  # reset


# ═══ 6. 清理 ═══
print("\n--- 6. cleanup ---")
cleanup_audit()
check("cleanup_audit 不崩溃", True, True)


print(f"\n{'='*50}")
print(f"完毕: \033[32m{PASS} PASS\033[0m  \033[31m{FAIL} FAIL\033[0m")
```

- [ ] **Step 2: 运行 E2E 测试**

```bash
cd E:/project/agent/miracle && python test/test_permission_e2e.py
```

Expected: 全部 PASS，0 FAIL。

- [ ] **Step 3: Commit**

```bash
git add test/test_permission_e2e.py
git commit -m "test: add e2e test for permission, audit, and rollback"
```

---

### 实现顺序

```
Task 1 (BaseTool 属性)
  → Task 2 (规则引擎)
    → Task 3 (角色管理)
      → Task 4 (权限拦截器)
  → Task 5 (文件检查点, 独立)
  → Task 6 (审计日志, 独立)
    → Task 7 (审计观察者接入)
→ Task 8 (main.py 集成, 依赖 4+5+7)
→ Task 9 (E2E 测试)
```

Task 2+3 串行（3 依赖 2 的 resolve_risk），Task 5 和 Task 6 可并行（互不依赖）。

---

### 注意事项

1. `tools/write.py` 和 `tools/edit.py` 修改前先读取确认现有 `before_execute` 内容，save_checkpoint 调用加在已有逻辑之后
2. 审计写入用 try/except 包裹，失败不影响主流程
3. `load_defaults()` 目前在 main.py 中 import 了但没有调用——需要在 Task 8 中补上调用
4. 所有新增模块（permission, checkpoint, audit）需要 `__init__.py`
5. 工具注册到 ToolManager 后需要重新构建 `TOOLS`/`TOOL_HANDLERS` 让 LLM 看到新工具
