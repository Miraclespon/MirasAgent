# Multi-Agent 架构

## 架构总览

本项目实现了一套 **Orchestrator-Worker 异步多智能体协作架构**，主 Agent 作为 orchestrator 统一派发任务，多个子 Agent 在后台线程中并行执行，结果异步注入到下一轮对话上下文。

```
┌──────────────────────────────────────────────────────────┐
│                  主 Agent (Orchestrator)                  │
│                                                          │
│  本轮: subagent(A) + subagent(B) + 干自己的活              │
│        → 三个 dispatch_id 立即返回，不阻塞                  │
│        → 回合结束                                         │
│                                                          │
│  下一轮开始:                                               │
│        → collect_results()                               │
│        → A 完成, B 还在跑 → 注入 A 的结果                   │
│        → LLM 看到 <SubagentResult> → 继续推理             │
│        → 再等 B                                           │
└──────────────────────────┬───────────────────────────────┘
                           │ 异步后台线程
              ┌────────────┼────────────┐
              ▼            ▼            ▼
          SubAgent A   SubAgent B   SubAgent C
              │            │            │
              └────────────┴────────────┘
                     各自独立上下文 + 独立工具
                     调完结果写回 _done 字典
```

---

## 核心组件

### 1. SubAgentSpec — 子智能体定义

文件：`subagents/spec.py`

子智能体的"身份证"，定义它是什么角色、能干什么：

```python
@dataclass
class SubAgentSpec:
    name: str              # 唯一标识
    description: str       # 职责描述 — 给 LLM 看，决定是否用这个助手
    system_prompt: str     # 角色提示词 — 嵌入到子智能体的 Identity section
    tools: list[str]       # 可用工具名列表
    model: str | None      # 可选，不填则继承主模型
    max_risk: int = 2      # 权限上限，超过此值的工具调用触发暂停
```

**设计要点：**
- `name` 是注册表索引，也是 LLM 调用时的钥匙
- `description` 必须写清楚调用场景
- `tools` 只存字符串名，运行时从 ToolManager 懒加载
- `max_risk` 子智能体的权限边界，超过后触发 PauseExecution → resolve_event HITL

### 2. Role 预设 — 角色模板

文件：`subagents/roles.py`

为 SubAgentSpec 提供角色模板，通过 `role` 字段自动填充 `tools`、`system_prompt`、`max_risk`，避免每次新增子智能体都要手动配置。

```python
ROLE_PRESETS = {
    "analyst": {
        "description": "分析问题、搜索信息、输出结构化摘要",
        "system_prompt": "你是分析专家 {name}。职责: {description}。你只能使用只读工具...",
        "tools": ["grep", "glob", "read_file"],
        "max_risk": 1,  # 只读，最低风险
    },
    "planner": {
        "description": "拆解任务、制定执行计划、分配子任务",
        "system_prompt": "你是规划专家 {name}。职责: {description}。拆解目标为独立的子任务...",
        "tools": ["grep", "glob", "read_file", "task_create", "task_update"],
        "max_risk": 1,
    },
    "executor": {
        "description": "执行具体编码任务、修改文件、运行命令",
        "system_prompt": "你是执行专家 {name}。职责: {description}。按计划高质量完成编码任务...",
        "tools": ["bash", "write_file", "read_file", "grep", "glob"],
        "max_risk": 3,  # 允许写文件、跑命令，较高风险
    },
    "reviewer": {
        "description": "审查代码质量、发现缺陷、提出改进建议",
        "system_prompt": "你是代码审查专家 {name}。职责: {description}。严格审查代码...",
        "tools": ["grep", "glob", "read_file"],
        "max_risk": 1,  # 只审不改
    },
}
```

**核心 API：**

```python
def get_role_preset(role: str) -> dict | None:
    """返回指定角色预设的深拷贝，找不到返回 None。"""
    
def list_roles() -> list[dict]:
    """返回所有可用角色列表，供 prompt 注入和外部查询使用。"""
```

**与 SubAgentSpec 的关系：**

```python
@dataclass
class SubAgentSpec:
    name: str
    description: str
    system_prompt: str = ""       # ← 默认空字符串
    tools: list[str] = field(default_factory=list)  # ← 默认空列表
    max_risk: int = 2
    role: str | None = None       # ← 新增字段，触发自动填充

    def __post_init__(self):
        if self.role:
            preset = get_role_preset(self.role)
            if preset is None:
                raise ValueError(f"Unknown role: {self.role}")
            # 自动填充（用户显式指定的字段优先）
            if not self.system_prompt:
                self.system_prompt = preset["system_prompt"].format(
                    name=self.name, description=self.description
                )
            if not self.tools:
                self.tools = preset["tools"]
            if self.max_risk == 2:  # 默认值时才覆盖
                self.max_risk = preset["max_risk"]
```

**使用示例：**

```python
# 方式 1：只指定 role，自动填充
spec = SubAgentSpec(name="researcher", description="研究技术概念", role="analyst")
# → tools=["grep", "glob", "read_file"], max_risk=1, system_prompt="你是分析专家 researcher..."

# 方式 2：role + 部分覆盖
spec = SubAgentSpec(name="custom_reviewer", description="审查安全性", role="reviewer",
                    tools=["grep", "read_file"])  # ← 显式覆盖 tools
# → tools=["grep", "read_file"], max_risk=1, system_prompt="你是代码审查专家 custom_reviewer..."

# 方式 3：不用 role，全手动配置
spec = SubAgentSpec(name="custom", description="自定义角色",
                    system_prompt="你是一个特殊的助手", tools=["bash", "write_file"], max_risk=3)
```

**设计要点：**
- `get_role_preset()` 返回**深拷贝**，避免修改预设污染后续调用
- `system_prompt` 中的 `{name}` 和 `{description}` 会被实际值替换
- 用户显式指定的字段优先级高于 role 预设（如 `tools` 不为空则不覆盖）
- `list_roles()` 供 `prompt/sections/subagents.py` 注入到系统提示词，让 LLM 知道有哪些可用角色

### 3. SubAgentRegistry — 启动时注册

文件：`subagents/registry.py`

全局单例，启动时 `init_subagents()` 注册所有 spec：

```python
class SubAgentRegistry:
    def register(self, spec)     # 注册，重名报错
    def get(self, name)          # 按名查找，找不到抛 KeyError
    def list_for_llm(self)       # 返回 [{name, description}]，供 prompt section 注入
    
    
_registry.register(subAgentSpec) # 注册一个新的agent
```

### 3. SubAgentRunner — 异步执行引擎

文件：`subagents/runner.py`

子智能体内部的核心循环。每个子智能体收到任务后独立执行：

```
单个子智能体：拿到 spec → 用自己的 system_prompt + 工具
→ astream 循环 → 直到 stop_reason != 'tool_use' → 返回最终文本。
```

```python
# 这就是subagent的loop
async def run(self, spec, task_description) -> str:
    # 1. 构建完整系统提示词（含 tools/workspace/skills/memory/identity/runtime）
    system_prompt = build_subagent_system_prompt(spec, tool_schemas)
    # 构建消息
	messages: list[dict] = [{"role": "user", "content": task_description}]
    # 2. astream 循环（最多 max_turns 轮）
    for turn in range(self.max_turns):
        response = await asyncio.to_thread(client.messages.create,
            system=system_prompt, messages=messages, tools=tool_schemas)

        # 如果不是tool_user，结束subagent的 loop
        if stop_reason != "tool_use": break

        # 3. 执行工具调用 + 权限检查
        for block in response.content:
            if risk_level(block) > spec.max_risk:
                raise PauseExecution(...)  # 暂停，等待 resolve_event
            handler.execute(**block.input)

    # 4. 从最后一条 assistant 消息提取最终文本
    return final_text
```

**关键设计：**
- **`build_subagent_system_prompt()`** — 复用主 Agent 的 PromptBuilder，只注册子 Agent 应有的 sections
- **用 `asyncio.to_thread()` 包装同步 client** — 不需要 AsyncAnthropic
- **上下文隔离** — 子智能体的 messages 列表完全独立
- **禁止递归** — 构建 tool_schemas 时 pop 掉 "subagent" 工具

### 4. Dispatcher — 后台派发 + 结果收集

文件：`subagents/dispatcher.py`

实现 Orchestrator-Worker 异步通信的核心模块：

```python
# 全局内存字典（线程安全）
_done: dict[str, str] = {}
_lock = threading.Lock()

# 向subagent派发任务，每派发一个任务就返回一个dispacth_id
def dispatch(spec, description, runner) -> str:
    """启动后台线程，返回 dispatch_id。不阻塞。"""
    dispatch_id = f"sub_{uuid4().hex[:6]}"
    def _run():
        try:
            output = asyncio.run(runner.run(spec, description))
        except PauseExecution as pause:
            output = format_paused_xml(pause)  # 暂停时返回 XML
        finally:
            _done[dispatch_id] = output
    threading.Thread(target=_run, daemon=True).start()
    return dispatch_id

def collect_results() -> dict[str, str]:
    """每轮 agent_loop 开始时调用，取出已完成的结果并清空。"""
```

**通信介质：** 带锁的全局内存字典，零文件 IO、零收件箱、零 polling。

注意：同一个 `subagent` 可以同时跑 N 份，互不干扰：

```
subagent(researcher, "研究单例模式") → dispatch → 线程1 → runner.run() → 独立的 messages[]
subagent(researcher, "研究工厂模式") → dispatch → 线程2 → runner.run() → 独立的 messages[]
```

`SubAgentSpec` 只是**一张蓝图**，不是运行时对象。每次 `dispatch()` 都拿这张蓝图新造一个线程+独立的 `messages` 列表，<mark>可以理解为派发了两个不同的`subagent`，但这两个`subagent`的身份都是`research`</mark>

### 5. SubagentTool — LLM 可见的派发工具

> subagent 也需要各种 tools，但是不应该有全部的 tools

文件：`tools/subagent.py`

```python
class SubagentTool(BaseTool):
    name = "subagent"
    args_schema = SubagentArgs  # subagent_type(静态) | name+system_prompt(动态) + description

    def execute(self) -> ToolResult:
        spec = resolve_spec(subagent_type or name+system_prompt)  # 静态查注册表 / 动态构造
        dispatch_id = dispatch(spec, description, runner)
        return ToolResult.success(
            f"Dispatched as {dispatch_id}. Result will appear in <SubagentResult> next turn."
        )
```

**两种模式：**
- **静态**：`subagent(subagent_type="researcher", description="...")` → 查注册表
- **动态**：`subagent(name="tmp", system_prompt="...", description="...")` → 现场构造

### 6. ResolveEventTool — 权限裁决

文件：`tools/resolve_event.py`

子智能体暂停后的恢复入口：

```python
class ResolveEventTool(BaseTool):
    name = "resolve_event"
    risk_level = 3  # 触发 HITL（auto_approve=2, max_risk=3）
    checkpointable = True

    def execute(self, event_id, approved, reason) -> ToolResult:
        state = EventBus.resolve(event_id)     # 取出暂停状态
        output = asyncio.run(runner.resume(state, approved, reason))  # 恢复执行
        return ToolResult.success(output)
```

HITL 弹框会显示子智能体被阻止的原始调用：

```
[!] Risk L3 > auto_approve L2. Need confirmation.
   [sub:coder] wants: bash({'command': 'python experiment.py'})
   Tool: resolve_event({'event_id': 'evt_xxx', 'approved': 'True'})
   Allow? [y/N]
```

**具体的过程**

```
subagent 内部 runner 循环:
  
  Turn 3:
    LLM → tool_call: bash(command="python experiment.py")

    handler = handlers.get("bash")
    tool_risk = getattr(handler, "risk_level", 4)  → L3 (base L2 + 代码执行 +1)

    if tool_risk > spec.max_risk:                   → 3 > 2 = True
        ┌─────────────────────────────────────────────────┐
        │ 1. 保存当前消息历史到 SubAgentState              │
        │ 2. bus.emit("permission_required", payload,      │
        │              state) → EventBus 存起来            │
        │ 3. raise PauseExecution(event_id, payload,      │
        │                           state)抛出错误         │
        └─────────────────────────────────────────────────┘

    ← PauseExecution 从 runner.run() 冒出来

  dispatcher._run() 捕获:
    except PauseExecution as pause:
    	# 将“权限消息”作为一条“伪完成消息”存入_done中，之后主Agent会通过collect_results查到这个消息
        _done[dispatch_id] = format_paused_xml(pause)

  ↓

下一轮 agent_loop:
  collect_results() → {"sub_xxx": "<subagent_paused>..."}
  → 给主 LLM 塞进消息

  ↓

主 LLM 看到:
  <subagent_paused>
    event_id: evt_8471ee37
    event_type: permission_required
    subagent: coder
    tool: bash
    args: {'command': 'python experiment.py'}
    risk_level: L3
    max_risk: L2
  </subagent_paused>
  → 调 resolve_event(event_id="evt_8471ee37", approved=True)
```

### 6. 状态保存

**状态会保存到磁盘 JSON**，但它是**双层存储**（内存 + 磁盘），各有用途。

第 1 层：内存（EventBus）

```python
# subagents/event_bus.py
class EventBus:
    _pending: dict[str, SubAgentState]  # 纯内存，进程结束就丢
```

**用途**：正常流程下，主智能体同一次会话内快速裁决，从内存取状态恢复，零 IO。

第 2 层：磁盘（Checkpoint）

```python
# subagents/checkpoint.py
class CheckpointManager:
    def save(self, state: RunState) -> bool:
        filepath = self._dir / f"sub_{state.run_id}.json"  # .checkpoints/subagents/sub_xxx.json
        filepath.write_text(json.dumps(asdict(state), ...))
```

**用途**：防止进程崩溃导致状态丢失，支持跨会话恢复。

<mark>`save()` 的调用时机（`runner.py`）</mark>

有 **3 处**调用了 `ckpt.save()`：

| 时机                     | 代码位置            | 保存内容                                               |
| :----------------------- | :------------------ | :----------------------------------------------------- |
| **① 暂停时**             | `runner.py:112-126` | 完整消息 + `pending_block`（待裁决的工具调用）         |
| **② 每次工具成功执行后** | `runner.py:143-151` | 更新后的消息 + `tool_calls_done`，`pending_block=None` |

加上 **1 处** `ckpt.delete()`：

| 时机         | 代码位置               | 含义               |
| :----------- | :--------------------- | :----------------- |
| **正常完成** | `runner.py:164`, `346` | 任务结束，清理快照 |

完整流程

```
子智能体执行中:
  工具1 执行成功 → ckpt.save() → sub_abc123.json (pending_block=None)
  工具2 执行成功 → ckpt.save() → sub_abc123.json (覆盖，pending_block=None)
  工具3 风险过高 → ckpt.save() → sub_abc123.json (pending_block={tool: bash, ...})
                 → EventBus 也存一份到内存
                 → 抛出 PauseExecution

主智能体裁决:
  resolve_event(event_id)
    → bus.resolve() 从内存取（正常路径，快）
    → 内存没有？→ resolve_from_checkpoint() 扫磁盘 JSON（崩溃恢复路径）
    → runner.resume(state, approved)
      → 继续执行
      → ckpt.save() 更新磁盘
      → 全部完成 → ckpt.delete() 清理
```



### 7. EventBus — 事件总线

文件：`subagents/event_bus.py`

子智能体暂停-恢复的中介：

```python
class EventBus:
    _pending: dict[str, SubAgentState]  # 暂停状态索引

    def emit(event_type, payload, state) -> PauseExecution:
        # 存状态 → 抛异常 → SubagentTool/dispatcher 捕获
    def resolve(event_id) -> SubAgentState:
        # 取出状态 → 归还给 ResolveEventTool
```

---

## 子智能体系统提示词构成

与主 Agent 共享 PromptBuilder 基础设施，但只注册子 Agent 应有的 sections：

```python
def build_subagent_system_prompt(spec, tool_schemas):
    b = PromptBuilder()
    b.register("tools",     tools.build,     priority=10)     # 只注入 spec.tools
    b.register("workspace", workspace.build, priority=20)
    b.register("recovery",  recovery.build,  priority=25)
    b.register("skills",    skills.build,    priority=30)
    b.register("memory",    memory.build,    priority=40)
    b.register("identity",  identity_build,  priority=90)     # "You are the coder sub-agent..."
    b.register("runtime",   runtime.build,   priority=100)
    b.set_provider("tools", tool_schemas)                      # 过滤后的工具
    return b.build()
```

**包含：** tools / workspace / skills / memory / recovery / runtime / identity  
**不包含：** subagents / multi_agent / task / knowledge

子智能体不需要嵌套、不需要建队、不需要管任务。

---

## 全链路流程

```
启动时:
  main.py init_subagents([researcher, coder])
     → registry.register(spec)
     → runner = SubAgentRunner()

运行时（Orchestrator-Worker 异步）:

  Turn N:
    LLM → subagent(researcher, "研究单例模式")
         → SubagentTool.execute()
              → registry.get("researcher")
              → dispatcher.dispatch(spec, desc, runner)
                   → threading.Thread(target=_run).start()
                   → return dispatch_id
         → ToolResult("Dispatched as sub_abc123")

    LLM → subagent(coder, "写脚本")
         → 同上 → dispatch_id = sub_def456

    LLM → 继续干自己的活（写文件、调 bash...）
    ── 本轮 end_turn ──

  Turn N+1:
    agent_loop 开始:
       collect_results()  →  {"sub_abc123": "单例模式结论..."}
       → <SubagentResult id="sub_abc123">结论...</SubagentResult>
       → print("[dispatch] injected 1 subagent result(s)")
    LLM 看到结果 → 写文件 / 继续推理
    ── 本轮 end_turn ──

  Turn N+2:
    collect_results()  →  {"sub_def456": "代码已写好"}
    LLM 看到 coder 的结果 → 继续...

权限暂停:
  sub:coder 内部调 bash → risk_check(L3 > max_risk=2)
     → raise PauseExecution("evt_xxx", payload)
     → dispatcher 捕获 → 存入 _done[dispatch_id] = <subagent_paused>XML
     → 下一轮 LLM 看到 <subagent_paused>
     → LLM 调 resolve_event("evt_xxx", approved=True)
     → EventBus.resolve()
     → runner.resume(state, approved=True)
     → 子智能体继续执行 → 结果回到下一轮 <SubagentResult>
```

---

## 监控与日志标识

控制台日志使用统一前缀标识：

| 前缀 | 含义 |
|------|------|
| `[sub:name] started:` | 子智能体启动 |
| `[sub:name] tool(args)` | 子智能体内执行工具 |
| `[sub:name] blocked: tool(args) [Lx > Ly]` | 子智能体触发权限暂停 |
| `[dispatch] name → dispatch_id (desc)` | 子智能体成功派发 |
| `[dispatch] injected N subagent result(s)` | 主 LLM 收到 N 个结果 |
| `[main]` | 主 LLM 的文本输出 |
| `[HOOK]` | 主 LLM 的工具调用 |

---

## 权限体系

```
                  ┌──────────────────┐
                  │  工具原始 risk    │
                  │  base(1-4)       │
                  └────────┬─────────┘
                           ▼
                  ┌──────────────────┐
                  │  风险规则引擎     │
                  │  +1 代码执行      │
                  │  +1 危险命令      │
                  │  +1 外部交互      │
                  └────────┬─────────┘
                           ▼
                  ┌──────────────────┐
                  │  final_risk      │
                  └────────┬─────────┘
                           ▼
        ╔══════════════════════════════╗
        ║    角色配置 (role_config)     ║
        ║  auto_approve: L2            ║
        ║  max_risk: L3                ║
        ╚══════════════════════════════╝
                   │
        ┌──────────┴──────────┐
        ▼                     ▼
   final_risk <= 2       final_risk >= 4
   静默放行                无 checkpointable → 硬拒绝
                          有 checkpointable → 弹框 HITL
   
   final_risk = 3          final_risk = 4 + checkpointable
   弹框 HITL               弹框 HITL
   
   子智能体特有:
   tool_risk > spec.max_risk → PauseExecution
```

---

## 与主 Agent 的对比

| 维度 | 主 Agent | 子 Agent |
|------|----------|----------|
| 状态 | 长期保持（agent_loop 内） | 每次 dispatch 独立 |
| 消息上下文 | 共享 messages 列表 | 独立 messages 列表 |
| 工具集 | 全部工具 | spec.tools 限定 |
| 系统提示词 | 全部 sections | 过滤后（无 subagents/task/multi_agent） |
| 执行 | 同步循环 | 异步后台线程 |
| 通信 | — | `_done` 内存字典回传 |
| 权限 | HITL | PauseExecution → resolve_event |
| 生命周期 | 整个会话 | 一次 dispatch → 返回 → 结束 |

---

## 文件归属

```
subagents/
├── __init__.py        — 公开 API (init_subagents, get_registry, get_runner)
├── config.py           — MAX_TURNS=15
├── spec.py             — SubAgentSpec 数据类
├── registry.py         — SubAgentRegistry
├── runner.py           — SubAgentRunner (astream 循环 + resume)
├── dispatcher.py       — Dispatcher (异步派发 + 结果收集)
├── prompt.py           — build_subagent_system_prompt()
├── events.py           — PauseExecution 异常 + SubAgentState
├── event_bus.py        — EventBus (emit/resolve)

tools/
├── subagent.py         — SubagentTool (LLM 可见的派发入口)
├── resolve_event.py    — ResolveEventTool (权限裁决)

prompt/sections/
├── subagents.py        — 注入 <available_subagents> 到主提示词
├── task.py             — 任务板 (含 subagent_type 渲染)

hooks/interceptors/
├── permission_bridge.py — resolve_event HITL 特殊处理
```

---

## 与任务系统 (DAG) 的关系

子智能体不直接操作任务系统。任务系统由主 LLM 手动管理：

主 LLM 的工作流：
```
create_task(subject="研究单例模式") → claim_task → 调 subagent → supplier_task
```

DAG 负责：任务依赖关系、状态跟踪、finish gate。  
子智能体负责：具体干活。  
两者通过主 LLM 间接关联。
