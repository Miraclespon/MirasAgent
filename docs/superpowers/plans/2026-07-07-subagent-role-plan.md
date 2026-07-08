# SubAgent Role 预设实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 为 SubAgentSpec 引入 `role` 字段，通过 analyst/planner/executor/reviewer 四种预设角色自动补齐 tools / system_prompt / max_risk

**Architecture:** 新增 `subagents/roles.py` 存角色预设，`SubAgentSpec.__post_init__` 和 `SubagentTool.execute()` 中 role 非空时从预设取默认值，用户显式字段覆盖预设。prompt section 注入 role 列表让 LLM 理解可用角色。

**Tech Stack:** 纯 Python，无新依赖

---

## 文件结构

| 文件 | 职责 | 操作 |
|------|------|------|
| `subagents/roles.py` | 四种 Role 预设定义 + 查找函数 | 新建 |
| `subagents/spec.py` | SubAgentSpec 加 `role` 字段 + 自动补齐 | 修改 |
| `tools/subagent.py` | SubagentArgs 加 `role`，动态创建走预设 | 修改 |
| `prompt/sections/subagents.py` | 注入 role 列表 + 用法说明 | 修改 |
| `main.py` | 现有 Spec 可选改用 role | 修改 |
| `test/tools/test_subagent_roles.py` | 单元测试 | 新建 |

---

### Task 1: 创建 Role 预设模块

**Files:**
- Create: `subagents/roles.py`

- [ ] **Step 1: 写 roles.py**

```python
"""SubAgent Role 预设 — 每种角色绑定默认 tools / system_prompt / max_risk。"""

# 只在包内使用，不加 __all__

ROLE_PRESETS = {
    "analyst": {
        "description": "分析问题、搜索信息、输出结构化摘要",
        "system_prompt": (
            "你是分析专家 {name}。职责: {description}。"
            "你只能使用只读工具。输出结构化分析结果，"
            "包括问题定位、关键发现和建议的下一步。"
        ),
        "tools": ["grep", "glob", "read_file"],
        "max_risk": 1,
    },
    "planner": {
        "description": "拆解任务、制定执行计划、分配子任务",
        "system_prompt": (
            "你是规划专家 {name}。职责: {description}。"
            "拆解目标为独立的子任务，制定执行顺序和依赖关系。"
            "只读不改代码。"
        ),
        "tools": ["grep", "glob", "read_file", "task_create", "task_update"],
        "max_risk": 1,
    },
    "executor": {
        "description": "执行具体编码任务、修改文件、运行命令",
        "system_prompt": (
            "你是执行专家 {name}。职责: {description}。"
            "按计划高质量完成编码任务。输出代码和解释，"
            "确保修改后代码可运行且不引入新问题。"
        ),
        "tools": ["bash", "write_file", "read_file", "grep", "glob"],
        "max_risk": 2,
    },
    "reviewer": {
        "description": "审查代码质量、发现缺陷、提出改进建议",
        "system_prompt": (
            "你是代码审查专家 {name}。职责: {description}。"
            "严格审查代码，挑出风格、逻辑、安全、性能方面的问题。"
            "给出具体改进建议。只审不改代码。"
        ),
        "tools": ["grep", "glob", "read_file"],
        "max_risk": 1,
    },
}


def get_role_preset(role: str) -> dict | None:
    """返回指定角色预设的深拷贝，找不到返回 None。"""
    preset = ROLE_PRESETS.get(role.strip().lower())
    if preset is None:
        return None
    import copy
    return copy.deepcopy(preset)


def list_roles() -> list[dict]:
    """返回所有可用角色列表，供 prompt 和外部查询使用。"""
    return [
        {"name": name, "description": cfg["description"],
         "tools": cfg["tools"], "max_risk": cfg["max_risk"]}
        for name, cfg in ROLE_PRESETS.items()
    ]
```

- [ ] **Step 2: 验证模块可导入**

```bash
cd E:\project\agent\miracle && python -c "from subagents.roles import ROLE_PRESETS, get_role_preset, list_roles; print(len(ROLE_PRESETS)); print(get_role_preset('analyst')['tools']); print(len(list_roles()))"
```

Expected: `4`, `['grep', 'glob', 'read_file']`, `4`

- [ ] **Step 3: Commit**

```bash
git add subagents/roles.py
git commit -m "feat: add SubAgent role presets (analyst/planner/executor/reviewer)"
```

---

### Task 2: SubAgentSpec 加 role 字段 + 自动补齐

**Files:**
- Modify: `subagents/spec.py`

- [ ] **Step 1: 修改 SubAgentSpec**

将 `subagents/spec.py` 替换为：

```python
"""SubAgentSpec — 子智能体的身份定义数据结构。"""

from dataclasses import dataclass, field


@dataclass
class SubAgentSpec:
    """子智能体定义。

    通过 role 字段可快速指定预设角色，自动补齐 tools / system_prompt / max_risk。
    不传 role 时保持现有行为（全手动）。
    显式传的字段始终覆盖 role 预设。
    """

    name: str
    description: str
    system_prompt: str = ""
    tools: list[str] = field(default_factory=list)
    model: str | None = None
    max_risk: int = 2
    role: str | None = None     # 可选，analyst/planner/executor/reviewer

    def __post_init__(self):
        if not self.role:
            return
        from subagents.roles import get_role_preset
        preset = get_role_preset(self.role)
        if preset is None:
            raise ValueError(
                f"Unknown role '{self.role}'. "
                f"Available: analyst, planner, executor, reviewer"
            )
        if not self.system_prompt:
            self.system_prompt = preset["system_prompt"].format(
                name=self.name, description=self.description,
            )
        if not self.tools:
            self.tools = preset["tools"]
        # max_risk: 默认值 2 时用预设覆盖，用户传非 2 值保留
        if self.max_risk == 2:
            self.max_risk = preset["max_risk"]
```

> 注：`SubAgentSpec` 由 `tools/subagent.py` 的 `execute()` 直接实例化。dataclass `field(default_factory=list)` 使得 `tools=[]` 和 `tools=None` 表现不同。上述实现中 `if not self.tools` 能正确区分空列表（未传）和非空列表（用户传了）。

- [ ] **Step 2: 验证**

```bash
cd E:\project\agent\miracle && python -c "
from subagents.spec import SubAgentSpec
# 只用 role
s = SubAgentSpec(name='test', description='test desc', role='analyst')
print(f'tools={s.tools}, max_risk={s.max_risk}')
print(f'prompt first 50 chars: {s.system_prompt[:50]}')
# role + 覆盖
s2 = SubAgentSpec(name='test2', description='desc', role='analyst', max_risk=3)
print(f'max_risk={s2.max_risk} (should be 3)')
# 不传 role
s3 = SubAgentSpec(name='test3', description='desc', system_prompt='hello', tools=['bash'], max_risk=2)
print(f'no role: tools={s3.tools}, max_risk={s3.max_risk}')
"
```

Expected:
```
tools=['grep', 'glob', 'read_file'], max_risk=1
prompt first 50 chars: 你是分析专家 test...
max_risk=3 (should be 3)
no role: tools=['bash'], max_risk=2
```

- [ ] **Step 3: Commit**

```bash
git add subagents/spec.py
git commit -m "feat: add role field to SubAgentSpec with preset auto-fill"
```

---

### Task 3: SubagentArgs 加 role 参数

**Files:**
- Modify: `tools/subagent.py`

- [ ] **Step 1: 修改 SubagentArgs 和 execute()**

将 `tools/subagent.py` 的 `SubagentArgs` 类替换为：

```python
class SubagentArgs(BaseModel):
    subagent_type: str | None = Field(
        default=None,
        description="注册表里的子智能体名称"
    )
    # ── 动态模式：role 一键配置 + 可选覆盖 ──
    role: str | None = Field(
        default=None,
        description="动态创建时的角色预设: analyst/planner/executor/reviewer。自动配置 tools/system_prompt/max_risk"
    )
    name: str | None = Field(
        default=None,
        description="动态创建：子智能体名称（role 模式下必填）"
    )
    system_prompt: str | None = Field(
        default=None,
        description="动态创建：覆盖 role 预设的 system_prompt"
    )
    tools: list[str] | None = Field(
        default=None,
        description="覆盖 role 预设的工具列表"
    )
    max_risk: int | None = Field(
        default=None,
        description="覆盖 role 预设的 max_risk"
    )
    description: str = Field(
        description="交给子智能体的任务描述"
    )
```

将 `execute()` 中动态创建路径（第 98-105 行）替换为：

```python
        elif name and (system_prompt or role):
            if role:
                from subagents.roles import get_role_preset
                preset = get_role_preset(role)
                if preset is None:
                    return ToolResult.fail(
                        f"Unknown role '{role}'. Available: analyst, planner, executor, reviewer"
                    )
                final_prompt = system_prompt or preset["system_prompt"].format(
                    name=name, description=description,
                )
                final_tools = tools or preset["tools"]
                final_risk = max_risk or preset["max_risk"]
            else:
                final_prompt = system_prompt
                final_tools = tools or ["grep", "glob", "read_file"]
                final_risk = max_risk or 2
            spec = Spec(
                name=name,
                description="",
                system_prompt=final_prompt,
                tools=final_tools,
                max_risk=final_risk,
            )
```

同步更新 `SubagentTool` 的 `description`：

```python
    description = (
        "委派任务给子智能体执行。"
        "静态: subagent(subagent_type=\"<name>\", description=\"...\")。"
        "动态: subagent(role=\"analyst\", name=\"...\", description=\"...\")，"
        "可选覆盖 tools/system_prompt/max_risk。"
    )
```

并更新 `validate_args`：

```python
    def validate_args(self, **kwargs) -> str | None:
        subagent_type = kwargs.get("subagent_type", "").strip() if kwargs.get("subagent_type") else ""
        name = kwargs.get("name", "").strip() if kwargs.get("name") else ""
        system_prompt = kwargs.get("system_prompt", "").strip() if kwargs.get("system_prompt") else ""
        role = kwargs.get("role", "").strip() if kwargs.get("role") else ""
        desc = kwargs.get("description", "").strip()

        if not desc:
            return "description is required"
        if len(desc) > 5000:
            return f"description too long ({len(desc)} chars, max 5000)"
        if not subagent_type and not (name and (system_prompt or role)):
            return "Must provide either subagent_type, or name+system_prompt, or name+role"
        return None
```

- [ ] **Step 2: 验证**

```bash
cd E:\project\agent\miracle && python -c "
from tools.subagent import SubagentArgs
import json
# 验证 schema
schema = SubagentArgs.model_json_schema()
props = schema.get('properties', {})
print('role' in props)
print(props.get('role', {}).get('description', '')[:50])
"
```

Expected: `True`, `动态创建时的角色预设`

- [ ] **Step 3: Commit**

```bash
git add tools/subagent.py
git commit -m "feat: add role parameter to SubagentArgs for role-based dynamic creation"
```

---

### Task 4: Prompt 注入 Role 列表

**Files:**
- Modify: `prompt/sections/subagents.py`

- [ ] **Step 1: 修改 build() 函数**

将 `prompt/sections/subagents.py` 替换为：

```python
"""Sub-agents section — 注入可用子智能体列表和角色预设到系统提示词。"""


def build(builder, query=None, **_kw) -> str:
    try:
        from subagents import get_registry
        from subagents.roles import list_roles
    except ImportError:
        return ""

    registry = get_registry()
    if registry is None:
        return ""

    from utils.utils import create_xml

    parts = []

    # 已注册的子智能体
    specs = registry.list_for_llm()
    if specs:
        lines = [f"{s['name']}: {s['description']}" for s in specs]
        parts.append(create_xml("available_subagents", lines=lines))

    # 可用角色预设
    roles = list_roles()
    if roles:
        role_lines = [
            f"{r['name']}: {r['description']} | tools=[{', '.join(r['tools'])}] | max_risk={r['max_risk']}"
            for r in roles
        ]
        parts.append(create_xml("available_subagent_roles", lines=role_lines))

    if not parts:
        return ""

    parts.append(
        "To use a registered sub-agent: subagent(subagent_type=\"<name>\", description=\"...\"). "
        "To create with role preset: subagent(role=\"analyst\", name=\"...\", description=\"...\"). "
        "To create fully custom: subagent(name=\"...\", system_prompt=\"...\", description=\"...\")."
    )
    return "\n".join(parts)
```

- [ ] **Step 2: 验证 prompt 输出**

```bash
cd E:\project\agent\miracle && python -c "
from prompt.sections.subagents import build
print(build(None)[:500])
"
```

Expected: 包含 `<available_subagents>`、`<available_subagent_roles>` 和用法说明

- [ ] **Step 3: Commit**

```bash
git add prompt/sections/subagents.py
git commit -m "feat: inject subagent role presets into system prompt"
```

---

### Task 5: 简化 main.py 现有 Spec

**Files:**
- Modify: `main.py:92-107`

- [ ] **Step 1: 改用 role**

将 `main.py` 第 92-107 行的 init_subagents 调用替换为：

```python
        init_subagents([
            SubAgentSpec(
                name="researcher",
                description="研究技术概念，搜索和整理信息，输出结构化摘要",
                role="analyst",
            ),
            SubAgentSpec(
                name="coder",
                description="编写和修改代码文件，实现具体功能",
                role="executor",
            ),
        ])
```

原有的 tools / system_prompt / max_risk 全部删除，由 role 预设自动填充。

- [ ] **Step 2: 验证启动不报错**

```bash
cd E:\project\agent\miracle && python -c "
from subagents import init_subagents
from subagents.spec import SubAgentSpec
init_subagents([
    SubAgentSpec(name='researcher', description='research', role='analyst'),
    SubAgentSpec(name='coder', description='code', role='executor'),
])
from subagents import get_registry
r = get_registry()
print(f'specs: {len(r)}')
s = r.get('researcher')
print(f'researcher tools={s.tools}, max_risk={s.max_risk}')
s2 = r.get('coder')
print(f'coder tools={s2.tools}, max_risk={s2.max_risk}')
"
```

Expected:
```
specs: 2
researcher tools=['grep', 'glob', 'read_file'], max_risk=1
coder tools=['bash', 'write_file', 'read_file', 'grep', 'glob'], max_risk=2
```

- [ ] **Step 3: Commit**

```bash
git add main.py
git commit -m "refactor: use role presets for built-in subagent specs"
```

---

### Task 6: 单元测试

**Files:**
- Create: `test/tools/test_subagent_roles.py`

- [ ] **Step 1: 写测试**

```python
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
```

- [ ] **Step 2: 跑测试**

```bash
cd E:\project\agent\miracle && python -m pytest test/tools/test_subagent_roles.py -v
```

Expected: 9 passed

- [ ] **Step 3: Commit**

```bash
git add test/tools/test_subagent_roles.py
git commit -m "test: add SubAgent role preset tests"
```
