# Prompt 系统改造设计

参照 CowAgent 的分节架构，用 PromptBuilder + Section Registry 实现可插拔的 prompt 组装系统，同时将 SkillRouter 检索重排结果注入 skills section。

## 设计思路

### 问题：System Prompt 的三大痛点

在 Agent 系统中，system prompt 是 LLM 的"操作系统"——它定义了 LLM 是谁、能做什么、怎么做。但传统的 prompt 构建方式有三个核心问题：

1. **单体耦合**：所有 prompt 段塞在一个文件/函数里，加一个新模块要改核心逻辑
2. **信息过载**：随着技能增多，全量塞入 prompt 会导致 token 爆炸（100 个技能 × 200 字 = 20K tokens，占了一半上下文窗口）
3. **静态注入**：技能的展示顺序固定，不随用户 query 动态调整，LLM 经常选错技能

### 解决方案：Section Registry + SkillRouter

我们的方案解决上述三个问题，核心是两个模式：

**模式一：Section Registry（解决耦合和扩展性）**

借鉴前端中间件和微内核的注册制思想，每个 prompt 片段是一个独立的 section 模块，通过 `register(name, builder, priority)` 注册到 PromptBuilder。PromptBuilder 本身不知道有哪些 section，只知道"我有一组排序好的 builder，依次调用"。

```python
builder.register("tools",   tools_section.build,   priority=10)  # 最前面
builder.register("skills",  skills_section.build,  priority=30)  # 中间
builder.register("runtime", runtime_section.build, priority=100) # 最后
prompt = builder.build(query=user_query)
```

新增模块 = 写一个 section 文件 + `register()` 一行，不需要改任何现有代码。

**模式二：SkillRouter 动态注入（解决 token 爆炸和选错问题）**

传统方案是 `技能列表 = 全量列出`。我们改成：

```
用户 query → SkillRouter.route(query) → 两阶段检索重排 → top-5 注入 prompt
                      │                        │
              Embedding 粗筛            Reranker 精排
              (80K→top-50)             (top-50→top-5)
```

最终 LLM 看到的不是 100 个技能名，而是 5 个**按相关度排序、带置信度分数**的候选技能。token 开销从 O(n) 降到 O(1)，同时选对率大幅提升。

### 三个设计原则

1. **开放-封闭原则**：Section 对扩展开放（register），对修改封闭（PromptBuilder 本身不感知具体 section）
2. **数据源依赖注入**：Section 不自己获取数据，而是通过 `builder._providers` 和 `builder._skill_provider` 获取，方便测试和替换
3. **向后兼容**：`get_system_prompt(context)` 签名不变，内部从旧函数重定向到新 PromptBuilder，零破坏性

---

## 改造目标

1. **扩展性**：新模块接入只需 `builder.register(name, build_fn, priority)` 一行
2. **SkillRouter 集成**：skills section 从全量列表改为检索重排后 top-5 注入
3. **向后兼容**：`main.py` 中 `get_system_prompt(context)` 接口不变

## 架构

```
之前：context dict → assemble_system_prompt() → 调用各个 build_xxx() 函数
之后：PromptBuilder + Section Registry → PromptBuilder.build() → 按 priority 排序执行
```

### PromptBuilder

```python
class PromptBuilder:
    def __init__(self):
        self._sections: list[Section] = []
        self._skill_provider: Callable | None = None
        self._providers: dict[str, Any] = {}

    def register(self, name: str, builder: Callable, priority: int = 50):
        """注册一个 prompt section。priority 越小越靠前。"""

    def set_skill_provider(self, provider):
        """注入技能路由函数。"""

    def set_provider(self, name: str, provider):
        """注入其他数据源（如 memory provider、knowledge provider）。"""

    def build(self, query: str | None = None, **kwargs) -> str:
        """按 priority 排序，依次调用 builder，拼接返回。"""
```

### Section 接口

每个 section 文件暴露：`build(builder, query=None, **kwargs) -> str`。返回空字符串表示本节不适用。

## Section 排序

| priority | name | 数据源 | 说明 |
|----------|------|--------|------|
| 10 | 工具系统 | TOOLS list | 名字+摘要+调用风格指南 |
| 20 | 工作空间 | WORKDIR | 路径规则 |
| 30 | 技能系统 | SkillRouter.route() | 检索重排 top-5 注入 |
| 40 | 记忆系统 | memory provider | 相关记忆+写入规则 |
| 50 | 知识系统 | knowledge provider | 预留，返回空 |
| 60 | 多Agent协议 | multi_agent | 协议规则 |
| 65 | 任务生命周期 | task system | 领取/完成规则 |
| 100 | 运行时 | time + model | 当前时间、模型 |

## Skills Section 改造

**之前**：`list_skills()` 列出全部技能名+描述，全量塞进 prompt。

**之后**：
1. `PromptBuilder.build(query=user_query)` 传入用户 query
2. Skills section 调用 `self._skill_provider(query)` → `SkillRouter.route(query)`
3. 返回 `RouteResult`，取 `candidates`（top-5 含分数+描述）
4. 格式化为排名列表注入 prompt
5. 无 query 时回退到全量技能列表

注入格式：
```
Available skills — ranked by SkillRouter:

1. code-review (0.87)
   Code review for quality, style, bugs
2. security-review (0.72)
   Security audit for SQL injection, XSS
3. meeting-summary (0.15)
   Meeting notes to structured summary

The top match is the best candidate.
Read its SKILL.md to use it.
```

## 文件结构

```
prompt/
├── __init__.py          # 导出 PromptBuilder, get_system_prompt
├── builder.py           # PromptBuilder 类 + Section Registry
├── sections/            # 每个 section 独立文件
│   ├── __init__.py
│   ├── identity.py      # 身份标识
│   ├── tools.py         # 工具系统
│   ├── workspace.py     # 工作空间
│   ├── skills.py        # 技能系统（SkillRouter 集成）
│   ├── memory.py        # 记忆系统
│   ├── knowledge.py     # 知识系统（预留空壳）
│   ├── multi_agent.py   # 多Agent协议
│   ├── task.py          # 任务生命周期
│   └── runtime.py       # 运行时信息
└── prompt.py            # 保留：update_context(), get_system_prompt() 缓存
```

## 向后兼容

`prompt/prompt.py` 保留 `update_context()` 和 `get_system_prompt()`，内部改用 `PromptBuilder`：

```python
_builder = None

def get_system_prompt(context: dict) -> str:
    global _builder
    if _builder is None:
        _builder = _create_default_builder()
    key = json.dumps(context, sort_keys=True, ensure_ascii=False, default=str)
    # ... existing cache logic
    return _builder.build(query=context.get("query"))
```

## 不改动

- `main.py` 中 `from prompt import get_system_prompt` 不变
- `update_context()` 的签名和返回值不变
- 现有 `build_xxx()` 函数迁移到 `sections/` 下各自文件，逻辑微调但不重写
- `identity.py` 兼做兼容性 person / 身份定义
