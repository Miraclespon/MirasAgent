# Miracle — AI Agent Framework

一个模块化的 AI Agent 框架，支持多智能体协作、记忆管理、技能路由、MCP 外部工具集成和上下文压缩。

## 架构概览

```
main.py (agent_loop)
  │
  ├─ ToolManager        — 工具注册与管理（内置 + MCP 外部工具）
  │   ├─ BaseTool        — 内置工具：bash, read, write, edit, grep, ...
  │   ├─ SubagentTool    — 派发子智能体
  │   ├─ ConnectMCP      — 连接外部 MCP Server
  │   └─ McpToolWrapper  — MCP 工具适配层
  │
  ├─ PromptBuilder      — 分节 system prompt 构建
  │   ├─ skills         — 技能路由注入（SkillRouter）
  │   ├─ memory         — 长期记忆注入（MemoryRetriever）
  │   ├─ subagents      — 可用子智能体列表
  │   └─ task           — 任务板
  │
  ├─ MemoryWriter       — 长期记忆管道（CoT 提取 → Evaluator → 去重 → 写入）
  │
  ├─ ContextCompressor  — 上下文压缩（L2 轻量 + L3 摘要 + reactive 应急）
  │
  └─ SubAgentRunner     — 子智能体执行引擎（后台线程 + checkpoint + EventBus）

McpToolRegistry         — MCP 多连接聚合（stdio / HTTP）
SkillRouter             — 技能向量检索 + 重排 + 参数提取
EventBus                — 子智能体暂停-恢复事件总线
CheckpointManager       — 子智能体执行状态快照（崩溃恢复）
```

## 核心系统

### 工具系统 (`tools/`)

内置工具通过 `BaseTool` 子类注册，`ToolManager` 统一管理。MCP 外部工具通过 `McpToolWrapper` 适配为相同接口。

| 工具 | 用途 |
|------|------|
| `bash` | 执行 shell 命令 |
| `read` | 读取文件 |
| `write` | 写入文件 |
| `edit` | 精确替换文件内容 |
| `glob` | 文件路径搜索 |
| `grep` | 文件内容搜索 |
| `subagent` | 派发子智能体 |
| `connect_mcp` | 连接 MCP Server |
| `disconnect_mcp` | 断开 MCP Server |
| `task` | 任务板创建/更新 |
| `resolve_event` | 子智能体权限裁决 |

### 多智能体 (`subagents/`)

Orchestrator-Worker 异步多智能体架构。主 agent 通过 `subagent` 工具派发子智能体，子智能体在后台线程中独立执行，结果在下一轮注入。

- **SubAgentSpec** — 子智能体身份定义（名称、描述、提示词、可用工具、权限上限）
- **SubAgentRunner** — 后台 astream 循环执行
- **SubAgentRegistry** — 启动时注册子智能体
- **Dispatcher** — 异步派发 + 结果收集
- **EventBus** — 暂停-恢复协议（HITL 权限裁决）
- **CheckpointManager** — 执行状态快照（崩溃恢复）

### 长期记忆 (`memory/`)

四类独立管道（user / feedback / project / reference），各自独立写入和检索。

- **提取**：CoT 推理链 → Evaluator 二次校验 → MD5 + 向量去重 → 写入文件 + Chroma
- **检索**：分槽并行召回 → Relevance + Recency + Importance 评分 → 冲突抑制
- **蒸馏**：跨四类提炼进 `core.md`，LRU + 过期双轨淘汰

### 技能路由 (`skills/`)

基于 Chroma 向量的技能检索 + Cross-Encoder 重排 + 参数提取。

- **SkillLoader** — 从 `.skills/` 目录加载技能文件
- **SkillIndexer** — Chroma 向量索引构建与增量同步
- **SkillRetriever** — Embedding 检索 top-50
- **SkillReranker** — Cross-Encoder / LLM 重排 top-5
- **ParameterMapper** — 参数提取

### MCP 集成 (`tools/mcp/`)

通过 Model Context Protocol 标准协议连接外部工具服务。

- **McpClient** — JSON-RPC 连接/发现/调用
- **StdioTransport** — 子进程 stdin/stdout 通信
- **HttpTransport** — Streamable HTTP POST
- **McpToolRegistry** — 多 Server 聚合 + 命名空间隔离（`mcp__server__tool`）

### 上下文压缩 (`compact/`)

- **L2 Light Compress** — 去除已完成的 tool 链（零 LLM）
- **L3 Deep Compress** — LLM 摘要 + 旧轮次剪裁
- **Reactive Compact** — API token 溢出时应急压缩

### 权限系统 (`permission/`)

基于风险等级的权限控制，支持 HITL（Human-In-The-Loop）。

## 快速开始

```bash
# 配置环境变量
cp .env.example .env
# 编辑 .env 填入 API Key

# 运行
python main.py
```

## 项目结构

```
main.py                 — agent_loop 入口
config.py               — 全局配置

tools/                  — 工具系统
  base.py               — BaseTool 抽象
  manager.py            — ToolManager
  mcp/                  — MCP 集成

subagents/              — 多智能体系统
  runner.py             — 异步执行引擎
  dispatcher.py         — 后台派发
  checkpoint.py         — 状态快照
  event_bus.py          — 事件总线

memory/                 — 长期记忆系统
  writer.py             — 写入管道
  retriever.py          — 分槽检索
  config.py             — 记忆配置

skills/                 — 技能路由系统
  skill_router.py       — 路由编排
  skill_indexer.py      — 向量索引
  skill_retriever.py    — Embedding 检索

compact/                — 上下文压缩
  pipeline.py           — 压缩管道

prompt/                 — 提示词工程
  builder.py            — 分节构建
  sections/             — 各节模板

checkpoint/             — 文件回滚
hooks/                  — 事件钩子
permission/             — 权限控制
task/                   — 任务板
vector_store/           — 向量存储抽象
model/                  — LLM / Embedding / Reranker 客户端
```
