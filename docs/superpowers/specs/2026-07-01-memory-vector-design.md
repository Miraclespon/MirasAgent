# 长期记忆向量化 + 向量数据库抽象层 设计

## 目标

1. 将 Chroma 操作从 `skills/skill_indexer.py` 中剥离，形成可复用的 `vector_store/` 独立模块
2. 基于 `vector_store/` 实现 `docs/思路/长期记忆/memory.md` 中设计的长期记忆系统（向量检索 + 分槽并行 + 冲突抑制 + 蒸馏 + 淘汰）
3. 将上下文压缩相关代码从 `memory/` 拆分到独立的 `compact/` 模块

## 一、模块拆分

### 现状

```
memory/
  __init__.py          # 导出 ContextCompressor + store API
  config.py            # memory + compact 混合配置
  store.py             # 文件记忆 CRUD（LLM 驱动，无向量）
  pipeline.py          # ContextCompressor（L1/L2/L3）
  micro_compact.py     # L1 + L2 实现
  summary_compact.py   # L3 LLM 摘要
```

问题：
- `memory/` 里混了长期记忆（store.py）和上下文压缩（pipeline/micro/summary），职责不清
- `store.py` 用 LLM 浏览目录做相关性筛选，不伸缩
- `skills/skill_indexer.py` 直接 `import chromadb`，其他模块无法复用

### 目标结构

```
vector_store/                    # 新：向量数据库抽象
  __init__.py
  base.py                        # VectorStore, VectorCollection, QueryResult
  chroma_store.py                # Chroma 实现
  json_store.py                  # 本地 JSON 实现（记忆模式 A）

memory/                          # 长期记忆（只保留记忆相关逻辑）
  __init__.py
  config.py                      # 记忆专用配置
  store.py                       # 文件 I/O + MEMORY.md 索引管理（改造，裁掉 LLM 检索）
  writer.py                      # 新：写入管道
  retriever.py                   # 新：分槽并行检索
  scorer.py                      # 新：Score 公式
  lifecycle.py                   # 新：双轨淘汰
  distiller.py                   # 新：跨四类蒸馏

compact/                         # 新：上下文压缩（从 memory/ 迁出）
  __init__.py
  config.py                      # 压缩专用配置
  pipeline.py                    # ContextCompressor（迁入）
  micro_compact.py               # L1 + L2（迁入）
  summary_compact.py             # L3（迁入）
```

`main.py` 的 import 从：

```python
from memory import ContextCompressor, extract_memories, consolidate_memories
```

变为：

```python
from compact import ContextCompressor
from memory import extract_memories, consolidate_memories, retrieve_memories
```

`memory/__init__.py` 不再导出 compact 相关符号。

## 二、vector_store/ — 向量数据库抽象

### 类型定义

```python
MetaValue = str | int | float | bool
Metadata = dict[str, MetaValue]  # Chroma 兼容 + JSON 可序列化

@dataclass
class QueryResult:
    ids: list[str]
    documents: list[str] | None = None
    metadatas: list[Metadata] | None = None
    embeddings: list[list[float]] | None = None
    distances: list[float] | None = None
```

### VectorCollection（单集合操作）

```python
class VectorCollection(ABC):
    name: str
    metric: str  # "cosine" | "euclidean"

    @abstractmethod
    def add(self, ids, embeddings, documents, metadatas=None) -> None: ...
    @abstractmethod
    def query(self, query_embedding, n_results=10, where=None) -> QueryResult: ...
    @abstractmethod
    def get(self, where=None) -> QueryResult: ...
    @abstractmethod
    def update(self, ids, metadatas=None, documents=None) -> None: ...
    @abstractmethod
    def delete(self, ids) -> None: ...
    @abstractmethod
    def count(self, where=None) -> int: ...
```

### VectorStore（集合管理）

```python
class VectorStore(ABC):
    @abstractmethod
    def get_or_create_collection(self, name, metric="cosine") -> VectorCollection: ...
    @abstractmethod
    def delete_collection(self, name) -> None: ...
    @abstractmethod
    def list_collections(self) -> list[str]: ...
```

### Chroma 实现

`ChromaVectorStore` + `ChromaVectorCollection` 封装 `chromadb.PersistentClient`，接口语义与 Chroma 原生一致。持久化路径由构造参数传入。

### JSON 实现

`JSONVectorStore` + `JSONVectorCollection` 将 embedding 存为本地 `index.json`（每类一个文件），适用于记忆系统的模式 A。余弦相似度用 numpy 或纯 Python 实现。

### SkillIndexer 的改造

`SkillIndexer` 不再 `import chromadb`，改为持有一个 `VectorCollection`：

```python
class SkillIndexer:
    def __init__(self, encoder, collection: VectorCollection):
        self.encoder = encoder
        self.collection = collection   # 注入，不再自己创建
```

`SkillRetriever` 同理。启动时由外部创建 `ChromaVectorStore`，调用 `get_or_create_collection("skills")` 注入。

## 三、memory/ — 长期记忆组件

### 3.1 store.py（改造）

保留文件 I/O 能力，裁掉 LLM 检索逻辑。方法命名严格区分：

- `write_memory_file(type, name, description, body) → path` — 写 .md 文件，返回文件路径
- `read_memory_index() → dict` — 解析 MEMORY.md 索引，返回各类型文件列表
- `read_memory_file(path) → str` — 读取记忆文件**全部内容**（含 frontmatter + body）
- `read_memory_frontmatter(path) → dict` — 仅解析 frontmatter（name, description, type, time, timestamp）
- `list_memory_files(type=None) → list[Path]` — 按类型列出文件
- `delete_memory_file(path)` — 删 .md + 从 MEMORY.md 移除对应行
- `update_memory_index(type, entry)` — 向 MEMORY.md 追加一条索引行

不再有 `select_relevant_memories`（被 Retriever 替代）和 `load_memories`（由调用方用 Retriever 结果自行注入）。

### 3.2 id 分配策略

向量库 id 按类别独立自增，与文件名解耦，通过 metadata 关联。

| 概念 | 示例 | 来源 |
|------|------|------|
| 向量库 id | `"1"`, `"2"`, `"3"` | 按 type 自增，`MemoryWriter` 内部维护计数器 |
| 文件名 | `project_testing.md`, `project_sql.md` | `{type}_{slug}.md`，slug 来自 LLM 提取的 `name` |
| metadata.file_path | `"project/project_testing.md"` | 存储相对路径，关联 id → 文件 |
| MEMORY.md 索引 | `- [project_testing.md] — 测试必须用真实数据库` | 引用文件名 |

- 自增计数器全局唯一：所有类型共用一个计数器，id 在整个记忆系统中不重复。删除后不复用，单向递增
- id 是简单数字，对人和 LLM 都友好，不引发幻觉
- 删除后不复用，计数器单向递增
- 同 slug 冲突时文件名追加 `_2`、`_3`（见 3.6 节），id 各自分配不同数字，通过 metadata.file_path 区分

**id 是向量库与文件之间的纽带**，三元一体：

```
写入：id="3" → metadata.file_path="project/project_testing.md" → 存入向量库
检索：query 返回 (id="3", metadata={file_path:..., ...})
      → store.read_memory_file(file_path) → 拿到 frontmatter + body
      → scorer 用 frontmatter 中的 time/timestamp 计算 Recency
删除：lifecycle 遍历文件 → 从 metadata 反查 id → 向量库 delete(id) + 删 .md + 更新索引
```

### 3.3 writer.py — 写入管道

流程中 id 由 LLM 提取结果的 `name` 字段（slug）直接生成：

```
LLM 提取结果 [{type, name, description, body, why}]
  │
  ▼ 丢弃 why 字段
  ▼ 哨兵过滤（"无"/"None"/"[]" → 跳过）
  ▼ MD5 去重（category_written_hashes[type]）
  ▼ 同 slug 冲突检查 → 追加序号 _2, _3（见 3.6 节）
  ▼ id = f"{type}_{name}" → store.write_memory_file() → .md 文件
  ▼ embedder.encode(body) → embedding
  ▼ collections[type].add(id, embedding, body, metadata)
  ▼ store.update_memory_index()
```

写入的 metadata 包含：name, description, type, time, timestamp，与 .md frontmatter 一致。

```python
class MemoryWriter:
    def __init__(self, collections: dict[str, VectorCollection],
                 embedder: BaseEmbedder, store: MemoryStore): ...
    def write(self, items: list[ExtractedItem]) -> WriteResult: ...
```

### 3.4 retriever.py — 分槽并行检索

```
用户查询 → embedder.encode(query)
  │
  ├── user_collection.query()      → Top 2-5
  ├── feedback_collection.query()  → Top 2-5
  ├── project_collection.query()   → Top 2-5
  └── reference_collection.query() → Top 2-5
  │
  ▼ 汇总 → scorer.score_all() → 统一排序
  ▼ 同类别内 pairwise 冲突抑制（4.5 节）
  ▼ 返回 Top-N
```

```python
class MemoryRetriever:
    def __init__(self, collections: dict[str, VectorCollection],
                 embedder: BaseEmbedder, scorer: MemoryScorer): ...
    def retrieve(self, query: str, top_k_per_category: int = 3,
                 final_n: int = 10) -> list[MemoryCandidate]: ...
```

返回的 `MemoryCandidate` 包含：文件路径、body 内容、type、各项分数、是否常青。

### 3.5 scorer.py — Score 公式

```
Score = w1 × Relevance + w2 × Recency + w3 × Importance
```

- **Relevance**: Cosine Similarity（直接从 VectorCollection.query 的 distance 换算）
- **Recency**: `exp(-ln(2) / 7 * age_days)`，常青条目 = 1.0
- **Importance**: 常青条目 ×1.5，普通条目 ×1.0

```python
class MemoryScorer:
    def __init__(self, w1=0.5, w2=0.3, w3=0.2): ...
    def score_one(self, candidate: MemoryCandidate,
                  query_embedding: list[float]) -> float: ...
    def score_all(self, candidates: list[MemoryCandidate],
                  query_embedding: list[float]) -> list[MemoryCandidate]: ...
```

### 3.6 lifecycle.py — 双轨淘汰

各类别独立计数、独立淘汰，参数全部来自 `memory/config.py`。具体规则见 memory.md 3.7 节。

```python
class MemoryLifecycle:
    def __init__(self, collections: dict[str, VectorCollection],
                 store: MemoryStore, distiller: MemoryDistiller,
                 config: MemoryConfig): ...

    def check_and_evict(self) -> EvictResult:
        """在每次检索或写入后调用，各类别独立判断"""
```

**轨道一：容量上限（按 `per_category_cap`）**
- 某类文件数 > cap → 按 LRU（timestamp 最老）删除 N 条
- 同步：VectorCollection.delete() + store.delete_memory_file() + MEMORY.md

**轨道二：过期（按 `max_age_days`）**
- age > max_age_days → 直接删除
- 同步同上。蒸馏到 core.md 的条目不受此限制（常青不删）

### 3.7 distiller.py — 蒸馏

参数来自 config。具体规则见 memory.md 第五节。

```python
class MemoryDistiller:
    def __init__(self, store: MemoryStore, config: MemoryConfig): ...

    def should_distill(self) -> bool:
        """任一类文件数 >= config.distill_threshold 时返回 True"""

    def distill(self) -> DistillResult:
        """异步执行，跨四类提炼 → core.md + dreams/YYYY-MM-DD.md"""
```

蒸馏是唯一跨四类边界的操作。输入四类所有 .md 文件 + 现有 core.md，LLM 按蒸馏规则合并/冲突更新/清理，输出 `[MEMORY]`（覆写 core.md）+ `[DREAM]`（写入审计日志）。

### 3.8 memory/config.py — 集中配置

所有可调参数集中在一个 dataclass 中，各组件通过依赖注入接收，不各自硬编码。分为记忆配置和提示词两部分：

**记忆配置：**

```python
@dataclass
class MemoryConfig:
    # 路径
    memory_dir: str = "~/.memory"

    # 写入
    per_category_md5_cache_size: int = 500  # MD5 去重缓存上限

    # 检索
    top_k_per_category: int = 3             # 每类召回数
    final_top_n: int = 10                   # 汇总后最终注入数
    relevance_weight: float = 0.5           # w1: 向量相关性
    recency_weight: float = 0.3             # w2: 时间衰减
    importance_weight: float = 0.2          # w3: 重要性
    recency_half_life_days: float = 7.0     # 时间衰减半衰期
    evergreen_importance_boost: float = 1.5 # 常青条目重要性加成

    # 冲突抑制
    conflict_similarity_threshold: float = 0.85  # 判定为"同一主题"的相似度阈值
    boost_factor: float = 1.2                    # 新版 boost 系数
    suppress_factor: float = 0.5                 # 旧版 suppress 系数

    # 淘汰
    per_category_cap: int = 50              # 每类文件数上限
    max_age_days: int = 60                  # 过期天数
    eviction_lru_batch: int = 5             # 每次淘汰最少删除数

    # 蒸馏
    distill_threshold: int = 15             # 任一类文件数 ≥ 此值触发蒸馏
    core_max_items: int = 50                # core.md 条目上限
```

**提示词配置：**

单独存放，见第五节。

## 四、compact/ — 上下文压缩

从 `memory/` 迁移现有三个文件，无需逻辑改动：

- `micro_compact.py` → 不动
- `summary_compact.py` → 不动
- `pipeline.py` → 改动一处：L3 修剪前调用 `MemoryWriter.write()`（触发写入时机 3.1 节）

`compact/config.py` 从 `memory/config.py` 中分离出压缩专用配置（TOOL_RESULT_BUDGET_BYTES、MAX_TURNS、TOKEN_RATIO 等）。

## 五、提示词设计

需要设计两个提示词：**提取提示词**（写入时用）和**蒸馏提示词**（合并时用）。

### 5.1 提取提示词

触发时机：L3 修剪前 / API 溢出应急前，对即将丢弃的消息做一次提取。

输入：即将被丢弃的消息 JSON（可能 10-20 轮对话）。

输出：JSON 数组 `[{type, name, description, body, why}]`，无事返回 `[]`。

#### 5.1.1 结构

```
[system]
  角色：记忆管理员，从对话中提取值得长期记住的信息
  四类定义 + 正例（哪些应该提取）
  反面示例（哪些不该提取）

[end system]

[user]
  现有记忆列表（供去重参考）
  即将丢弃的对话内容
[end user]
```

#### 5.1.2 角色定义

一句话：你是记忆管理员，任务是从即将丢弃的对话中提取值得长期记住的信息。

核心约束：**只提取三个月后仍有价值的信息**。

#### 5.1.3 四类定义 + 正例

每一类给出明确的判定标准和正面示例：

```
type: user     — 用户偏好、习惯、工作风格、技术水平
  例："我不喜欢用 class，用 dataclass 就行"
  例："我对 React 不熟，解释的时候多给示例"

type: feedback — 用户对 agent 行为的纠正或确认（双向）
  纠正例："不要用 var，用 const/let"
  确认例："对，以后就这样做"（记录被确认了什么行为）

type: project  — 项目事实、技术栈、架构决策、截止日期
  例："这个项目用的 FastAPI + SQLAlchemy"
  例："截止日期 7月15号"

type: reference — 外部系统指针（文件路径、链接、工具名）
  例："Pinecone 控制台在 console.pinecone.io"
  只存指针，不存内容
```

#### 5.1.4 反面示例（防止鸡毛蒜皮）

这是约束 LLM 不过度提取的最有效手段，和正例放一起以对比形式呈现：

```
【不提取 — 以下类型直接忽略】
  - 纯操作请求："帮我跑一下命令"、"读一下这个文件"
  - 临时的文件查找："auth.py 在哪里"
  - 单次交互纠正："哦不对，改回去"（没有模式的单次修正是噪音）
  - 闲聊/问候："今天天气不错"、"吃饭了吗"
  - 无结论的报错："这个报错了" → 如果没有给出解决办法，不提取
  - 重复确认：和已有记忆内容完全一致的确认（已有记忆列表中已存在）
```

#### 5.1.5 自检问题

在 prompt 末尾要求 LLM 对每条候选记忆过一遍：

> 对于每条候选记忆问自己：三个月后别人看这条，还有用吗？如果否，不提取。

#### 5.1.6 对 why 字段的硬性要求

`why` 是 LLM 的推理辅助字段，**不存入记忆文件**。它的作用是在提取阶段强制模型自问"这条为什么值得记"——如果连一个实质性的理由都写不出，说明该条不该提取。

`why` 必须是实质内容：

```
bad:  "用户提过"  → 废话，说明这条不值得记
good: "用户明确声明偏好，影响后续所有代码生成的技术选型"
```

如果为什么值得记住只能用废话来填，说明不该被提取。代码在写入时丢弃 `why` 字段，仅保留 `type`、`name`、`description`、`body`。

#### 5.1.7 输出格式

严格 JSON 数组，每个元素包含：

| 字段        | 类型   | 说明                                                         |
| ----------- | ------ | ------------------------------------------------------------ |
| type        | string | user / feedback / project / reference                        |
| name        | string | 文件名 slug，如 `user_dataclass_prefer`                      |
| description | string | 一行摘要，供索引文件用                                       |
| body        | string | 完整内容，markdown 格式                                      |
| why         | string | 【仅提取用，不存盘】为什么值得长期记住（实质性理由，用于约束 LLM 谨慎筛选） |

无事时返回 `[]`。

#### 5.1.8 禁止事项

- 严禁编造对话中不存在的信息
- 严禁推测用户的意图或偏好
- 严禁添加材料之外的任何内容
- 严禁重复已有记忆中已存在的内容（参考提供的现有记忆列表）

### 5.2 蒸馏提示词

触发时机：记忆文件数 ≥ 15 时，异步执行。

输入：所有记忆文件的内容 + 现有 `core.md`（核心记忆）。

输出：更新后的 `core.md` 完整正文 + `[MEMORY]` 和 `[DREAM]` 两部分。

#### 5.2.1 结构

```
[system]
  角色：记忆整理师
  蒸馏规则（合并/新增/冲突/清理/上限/禁止编造）
[end system]

[user]
  当前 core.md 内容
  近期记忆文件列表（全部内容）
[end user]
```

#### 5.2.2 角色定义

一句话：你是记忆整理师，将散落的记忆文件提炼为精简的核心记忆。

#### 5.2.3 蒸馏规则

```
在现有记忆基础上整理，输出完整更新内容：

- 合并提炼：含义相近的多条合并为一条高密度表述
- 新增萃取：从记忆文件中提取值得永久保留的新信息
- 冲突更新：新旧矛盾时，以新信息为准，替换旧条目
- 清理无效：删除临时性记录、空白条目、格式残留、无意义内容
- 删除冗余：已被更精炼表述涵盖的旧条目应删除
- 上限 50 条，每条一句话概括
- 用 "- " 开头，不带日期前缀
- 严禁编造：只能基于提供的材料
```

#### 5.2.4 输出格式

```
[MEMORY]
- 条目一
- 条目二
...

[DREAM]
本次整理的发现：
- 发现了哪些重复或矛盾
- 从记忆文件中提取了什么新洞察
- 做了哪些清理和优化
```

`[MEMORY]` 部分覆写 `core.md`，`[DREAM]` 部分写入 `dreams/YYYY-MM-DD.md` 供审计。





## 六、集成点

### 启动时

1. 创建 `ChromaVectorStore`（或 `JSONVectorStore`）
2. 创建/获取 5 个 collection：`skills`, `memory_user`, `memory_feedback`, `memory_project`, `memory_reference`
3. 将 skills collection 注入 `SkillIndexer` / `SkillRetriever`
4. 将 4 个 memory collection 注入 `MemoryWriter` / `MemoryRetriever` / `MemoryLifecycle`
5. 创建 `MemoryWriter`、`MemoryRetriever`、`MemoryLifecycle`、`MemoryDistiller`

### agent_loop 每轮

```
1. MemoryRetriever.retrieve(query) → 注入 system prompt
2. LLM 调用
3. 工具执行
4. ContextCompressor.compress() → L3 前触发 MemoryWriter.write()
5. MemoryLifecycle.check_and_evict()
6. 如果 should_distill() → 异步 MemoryDistiller.distill()
```

### Skills 模块

```
SkillRouter.startup()
  → VectorStore.get_or_create_collection("skills")
  → SkillIndexer(encoder, collection)
  → SkillRetriever(encoder, indexer)
```

其他逻辑不变。

## 七、文件变更清单

| 操作 | 文件 |
|------|------|
| **新建** | `vector_store/__init__.py`, `base.py`, `chroma_store.py`, `json_store.py` |
| **新建** | `memory/writer.py`, `retriever.py`, `scorer.py`, `lifecycle.py`, `distiller.py`, `prompts.py` |
| **新建** | `compact/__init__.py`, `compact/config.py` |
| **改造** | `memory/__init__.py` — 裁掉 compact 导出，新增 memory 导出 |
| **改造** | `memory/config.py` — 裁掉压缩配置，保留记忆配置 |
| **改造** | `memory/store.py` — 裁掉 LLM 检索，保留文件 I/O |
| **改造** | `skills/skill_indexer.py` — 去掉 chromadb import，注入 VectorCollection |
| **改造** | `skills/skill_retriever.py` — 从 indexer.collection 改为注入的 VectorCollection |
| **迁入** | `compact/pipeline.py` ← `memory/pipeline.py`（加 Writer 调用） |
| **迁入** | `compact/micro_compact.py` ← `memory/micro_compact.py`（无改动） |
| **迁入** | `compact/summary_compact.py` ← `memory/summary_compact.py`（无改动） |
| **改造** | `main.py` — import 路径更新 |
| **更新** | `test/` 下有引用的测试文件 |
| **删除** | `memory/pipeline.py`, `memory/micro_compact.py`, `memory/summary_compact.py`（迁出后删除） |
