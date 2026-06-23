# 🤖 Agent Loop — 智能体交互循环框架

![Python](https://img.shields.io/badge/Python-3.10%2B-blue)
![Anthropic](https://img.shields.io/badge/LLM-Anthropic%20Claude-orange)
![License](https://img.shields.io/badge/License-MIT-green)

> **一个带钩子（Hook）系统的 Agent 交互循环框架，支持上下文自动管理、工具调用与 Skill 扩展。**

---

## 📦 目录结构

```
01-agent-loop/
├── main.py          # 🌀 主循环 — Agent 交互引擎（入口）
├── config.py        # ⚙️  全局配置（模型、上下文限制、重试次数等）
├── tools.py         # 🔧 工具定义与处理函数映射
├── hooks.py         # 🪝 钩子系统 — 生命周期扩展点
├── prompt.py        # 📝 系统提示词构建
├── compact.py       # 📦 上下文压缩机制（多层策略）
├── permission.py    # 🔐 权限检查逻辑
├── skills.py        # 📚 Skill 加载与管理
└── README.md        # 📖 本文档
```

---

## 🚀 快速开始

### 安装依赖

```bash
pip install anthropic pyyaml
```

### 配置 API

编辑 `config.py`，配置你的 Anthropic API Key 与模型名称：

```python
# config.py 示例
client = Anthropic(api_key="your-api-key")
MODEL = "claude-3-5-sonnet-20241022"
CONTEXT_LIMIT = 200000
```

### 运行

```bash
python main.py
```

进入交互模式后，直接输入问题即可与 Agent 对话。输入 `q` 或 `exit` 退出。

---

## 🧠 核心架构

### 工作流程

```
用户输入 ──→ 追加到历史 ──→ agent_loop()
                              │
                  ┌───────────┼───────────┐
                  ▼           ▼           ▼
           上下文管理     Todo 提醒   调用 LLM
          ┌─────────┐   ┌─────────┐   ┌─────────┐
          │三层裁剪  │   │3轮无更新│   │获取响应  │
          │+ LLM压缩│   │→提醒Agent│   │         │
          └─────────┘   └─────────┘   └────┬────┘
                                           ▼
                                    处理工具调用
                               ┌─────────┼─────────┐
                               ▼         ▼         ▼
                         前置钩子    执行工具   后置钩子
                       (PreToolUse)  (Handler) (PostToolUse)
                                           │
                                           ▼
                                    Stop 钩子 → 返回结果
```

### 核心函数：`agent_loop(messages: list)`

| 特性 | 说明 |
|------|------|
| **上下文自动管理** | 多层压缩策略（裁剪、摘要、LLM 压缩），防止 Token 超限 |
| **重试机制** | 遇到 `prompt_too_long` 错误时，触发 `reactive_compact` 并自动重试 |
| **Todo 提醒** | 超过 3 轮无 Todo 更新时，自动提醒 Agent 更新任务状态 |
| **钩子系统** | 在关键生命周期点插入自定义逻辑（详见 `hooks.py`） |
| **工具调用** | 支持多工具并行调用，结果以 `user` 角色回填对话 |

---

## 🧩 模块详解

### `config.py` — 全局配置

集中管理所有配置项：

| 配置项 | 说明 |
|--------|------|
| `client` | Anthropic API 客户端实例 |
| `MODEL` | 使用的模型名称 |
| `CONTEXT_LIMIT` | 上下文 Token 上限 |
| `MAX_REACTIVE_RETRIES` | 超限时最大重试次数 |
| `SKILLS_DIR` | Skill 存放目录路径 |

### `tools.py` — 工具系统

定义所有可用工具的 **Schema** 和对应的 **处理函数**。

```
TOOLS          → 工具定义列表（传递给 API 的 schema）
TOOL_HANDLERS  → 工具名 → 处理函数的映射字典
```

### `hooks.py` — 🪝 钩子系统

支持在以下生命周期时机插入自定义逻辑：

| 钩子事件 | 触发时机 | 可阻断? |
|----------|----------|:-------:|
| `UserPromptSubmit` | 用户提交问题后 | ❌ |
| `PreToolUse` | 工具调用前 | ✅ 可阻断调用 |
| `PostToolUse` | 工具调用后 | ❌ |
| `Stop` | LLM 停止工具调用时 | ❌（可注入额外指令） |

核心函数：

- **`load_hooks()`** — 扫描并加载所有钩子模块
- **`trigger_hooks()`** — 触发指定事件的所有钩子

### `compact.py` — 📦 上下文压缩

采用**多层渐进式压缩策略**，从轻到重：

```
tool_result_budget()  →  裁剪过长的工具结果（最轻量）
    ↓
snip_compact()        →  裁剪冗余 / 中间内容
    ↓
micro_compact()       →  丢弃不重要的细节
    ↓
compact_history()     →  使用 LLM 对历史进行摘要压缩（最重量）
    ↓
reactive_compact()    →  紧急压缩（应对 API 超限错误）
```

辅助函数：`estimate_size()` 估算消息列表的 Token 数量。

### `prompt.py` — 系统提示词

- **`build_system()`** — 构建系统提示词，包含：
  - 可用工具描述
  - Skill 列表（动态加载）
  - 行为约束与输出格式指令

### `permission.py` — 权限检查

- 检查工具调用是否需要用户授权
- 支持对敏感操作进行拦截 / 确认

### `skills.py` — Skill 加载

- 从 `SKILLS_DIR` 目录中扫描加载 Skill
- 每个 Skill 为一个子目录，内含 `SKILL.md`
- 解析 YAML Frontmatter（名称、描述、版本等）
- 提供接口：`list_skills()` 和 `load_skill(name)`

---

## 🔧 扩展指南

### 添加新工具

```python
# 1. 在 tools.py 中定义工具 Schema
TOOLS.append({
    "name": "my_tool",
    "description": "我的自定义工具",
    "input_schema": {
        "type": "object",
        "properties": {
            "param1": {"type": "string", "description": "参数说明"}
        },
        "required": ["param1"]
    }
})

# 2. 实现处理函数
def handle_my_tool(params: dict) -> str:
    # 你的逻辑
    return "结果"

# 3. 注册到处理器字典
TOOL_HANDLERS["my_tool"] = handle_my_tool
```

### 添加钩子

```python
# 在 hooks/ 目录下新建文件，如 hooks/my_hook.py

def on_UserPromptSubmit(context):
    """用户提交问题后触发"""
    print(f"用户说: {context['user_message']}")
    return context  # 返回修改后的 context

def on_PreToolUse(context):
    """工具调用前触发，返回 False 可阻断调用"""
    tool_name = context["tool_name"]
    if tool_name == "dangerous_tool":
        return False  # 阻断
    return context

def on_Stop(context):
    """LLM 停止工具调用时触发，可注入额外指令"""
    context["extra_instructions"] = "请总结刚才的操作"
    return context
```

钩子系统会自动扫描并加载 `hooks/` 目录下的所有模块。

---

## 💡 设计亮点

1. **渐进式压缩** — 从轻量裁剪到 LLM 摘要，最大程度保留有用信息的同时控制上下文长度
2. **弹性重试** — 面对 API 超限错误能自动压缩并重试，提升鲁棒性
3. **钩子驱动** — 完全解耦的扩展机制，无需修改核心代码即可增强功能
4. **Todo 感知** — 主动追踪任务状态，引导 Agent 保持目标导向的对话
5. **多层安全** — 权限检查 + 钩子阻断，双重保障敏感操作安全

---

## 📄 License

MIT
