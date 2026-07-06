# SkillRouter 集成设计

将 SkillRouter 式两阶段检索重排流水线集成到现有的 skills 模块，支持数千~数万技能池的语义检索 + 精准匹配 + 参数自动提取。

## 需求背景

- **A. 检索召回**：技能池规模预计达到数千~数万，需要 embedding 语义检索替代全量塞 prompt
- **B. 精准匹配**：技能名称/描述相似但功能不同，必须看完整 body 区分，需要重排
- **C. 参数提取**：从用户输入自动提取关键信息填入技能调用参数

## 模型选型

- **Embedding 模型**：SkillRouter-Embedding-0.6B（向量召回阶段）
- **Reranker 模型**：SkillRouter-Reranker-0.6B（精排阶段）
- **参数提取**：复用项目现有 Agent LLM，不需要新模型

## 模块架构

```
用户 query
    │
    ▼
SkillRouter (编排层)
    │
    ├─ 1. SkillRetriever     → Chroma 向量检索 → top-50
    ├─ 2. SkillReranker      → 0.6B Reranker 打分 → top-5
    └─ 3. ParameterMapper    → LLM 提取参数 → Dict[str, Any]
    │
    ▼
RouteResult { skill, params, candidates, score }
```

依赖关系：
- SkillLoader（已有）→ 加载技能文件 → Dict[str, SkillEntry]
- SkillIndexer（新增）→ 编码技能并写入 Chroma → 持久化向量索引
- SkillRetriever（新增）→ query 编码 + Chroma 检索 → top-K
- SkillReranker（新增）→ Reranker yes/no 打分 → 重排
- SkillRouter（新增）→ 编排上述模块
- ParameterMapper（新增）→ 从 query 提取参数

## 模块详细设计

### 1. SkillIndexer

**职责**：将技能池编码为向量并持久化到 Chroma。

**格式化**：使用 struct 格式（避免 `|` 分隔符冲突）：
```
<Skill>
<Name>meeting-summary</Name>
<Description>将会议文字记录整理为结构化纪要</Description>
<Body>## 会议内容...</Body>
</Skill>
```

**存储**：Chroma PersistentClient
- Vector space: cosine
- Metadata: name, description, file_path, source, active
- Document: 原始格式化文本（调试用）

**操作**：
- `build_index(skill_map)` — 全量构建
- `add_skill(skill_id, skill)` — 增量追加
- `remove_skill(skill_id)` — 物理删除
- `deactivate_skill(skill_id)` — 逻辑删除（active=False）

**触发时机**：

| 时机 | 行为 | 耗时 |
|------|------|------|
| 启动时 | 对比文件系统 vs Chroma，自动新增/失效 | 秒级（diff + 增量编码） |
| 运行时新增 | `router.add_skill(skill_entry)` 或 `SkillIndexer.add_skill()` | ~几十 ms |
| 运行时删除 | `router.remove_skill(skill_id)` 或文件物理删除 | 瞬时（标记） |
| 手动全量重建 | `router.rebuild_index()` | 分钟级（取决于技能数量） |

**启动同步流程**：
```
SkillLoader.load_all_skills() → 当前文件系统中的技能集合 (A)
Chroma collection.get()        → 索引中已存在的技能集合 (B)

新增 = A - B  → 逐个 encode + add（增量）
删除 = B - A  → 逐个 deactivate（标记 inactive=False）
一致 = A ∩ B  → 跳过
```
这样启动时不需要全量重编码，只处理差异部分。

**运行时新增流程**：
1. 用户在 `.skills/` 下添加新的 SKILL.md 文件
2. SkillLoader 发现并加载为新 SkillEntry
3. 调用 `SkillIndexer.add_skill(skill_id, skill)`：
   - `format_skill_struct(skill)` → 结构化文本
   - `encoder.encode(text)` → 向量
   - `collection.add(ids, embeddings, metadatas, documents)` → 写入 Chroma
4. 立即生效，下一次 `route()` 调用即可检索到

**运行时删除流程**：
1. 用户删除 SKILL.md 文件（或调用 `remove_skill()`）
2. **软删除**（默认）：`collection.update(ids=[skill_id], metadatas=[{"active": False}])`
   - 向量保留在索引中，`where={"active": True}` 自动过滤
   - 可恢复：把 active 改回 True 即可
3. **硬删除**（可选）：`collection.delete(ids=[skill_id])`
   - 向量从 Chroma 中物理删除
   - 不可恢复
4. 当 inactive 数量超过总数的 20% 时，日志提示建议全量 rebuild

### 2. SkillRetriever

**职责**：编码 query + 向量相似度检索。

**流程**：

1. 格式化 query（加 Instruct 前缀）
2. 调用 Embedding 模型编码 → query vector
3. `collection.query(query_embeddings, n_results=50, where={"active": True})` 从Chroma中查询相似的
4. 返回 top-50 candidates（含 distance + metadata）

### 3. SkillReranker

**职责**：用 0.6B Causal LM 对候选逐个打分重排。<mark>交叉编码重排序</mark>

**Prompt 格式**（struct）：

```
<Instruct>: Given a coding task description, judge whether the skill document is relevant...
<Query>: 用户任务描述
<Skill>:
<Name>: 技能名
<Description>: 技能描述
<Body>: 技能正文（截取前 2000 字符）
```

**打分**：`score = logits["yes"] - logits["no"]`，连续值，正值越大越相关。

**参数**：
- 检索 top-K: 50
- 重排输入: top-20
- 最终输出: top-5
- body 截断: 2000 字符
- batch size: 8

为什么使用`Cross-Encoder`，而不是`Bi-Encoder`呢？

| 对比维度          | **Cross-Encoder（重排序专用）**                              | **Bi-Encoder（初筛专用）**                                   |
| :---------------- | :----------------------------------------------------------- | :----------------------------------------------------------- |
| **输入方式**      | `[CLS] 查询 [SEP] 文档 [SEP]`，**拼接后联合编码**            | 查询和文档**分别独立编码**                                   |
| **原理**          | 对`Query`和`Document`拼接形成的内容进行自注意力计算：计算每个词与其他词之间的注意力分数 | 计算`Query Vector`和`Document Vector`之间的相似度            |
| **词级交互**      | **有**。文档中的"苹果"能直接关注到查询中的"水果"或"手机"，实现消歧 | **无**。两者在编码阶段完全隔离，最终只比一个向量夹角         |
| **准确性**        | **极高**。能捕捉否定、条件、指代等复杂逻辑（如"不包含XX的文档"） | **有瓶颈**。容易被高频共现词误导，忽略深层语义               |
| **计算成本**      | **O(n²)**，且**无法预计算**。每个（查询，文档）对都要实时推理 | **O(1)**（检索时）。文档向量可离线建库，查询只需做一次向量化 |
| **适用规模**      | **≤100个候选**。超过这个数，延迟和成本会线性暴涨             | **百万级以上**。这是它的主场，毫秒级响应                     |
| **在RAG中的角色** | **精排（Re-rank）**：决定最终送给LLM的那几个文档             | **召回（Retrieve）**：从知识库的大海里捞出第一桶金           |

### 4. SkillRouter

**职责**：编排流水线，不负责具体业务逻辑。

**接口**：

```python
def route(self, query: str) -> RouteResult:
```
- 阶段1：SkillRetriever.retrieve(query, top_k=50)
- 阶段2：SkillReranker.rerank(query, candidates, top_n=5)
- 阶段3：ParameterMapper.extract(query, best_skill)

**返回值** `RouteResult`：
- `skill: SkillEntry` — 最佳匹配技能
- `params: Dict[str, Any]` — 提取的参数
- `candidates: List[RankedSkill]` — 备选技能（含分数）
- `score: float` — 置信度

### 5. ParameterMapper

**职责**：从用户输入中提取参数，填入技能调用。

**参数 Schema 定义**（在 skill frontmatter 中）：
```yaml
metadata:
  params:
    - name: meeting_text
      type: string
      required: true
      description: 会议的原始文字记录
    - name: title
      type: string
      required: false
      description: 会议标题
```

**提取流程**：
1. 从 `SkillEntry.packageInfo` 读取 params schema
2. 若未定义 schema，返回空 dict
3. schema + query 拼成 prompt → Agent LLM 提取 → JSON 格式返回
4. 校验 required 参数

## 初始化skill

- 对所有的`skills`的`metadata、content`进行编码，然后存入到`Chroma`中

这是为了保证完整的语义信息，根据Anthropic的文章，在skills检索时，`content`起到了决定性作用

```python
def sync(self, skill_map):
    fs_ids = set(skill_map.keys())       # 当前文件系统里的 skill
    existing = self.collection.get()
    db_ids = set(existing.ids)           # 已经编码过的 skill

    to_add = fs_ids - db_ids             # 只有新增的才编码
    to_deactivate = db_ids - fs_ids      # 被删除的标记为非活跃

    for skill_id in to_add:              # 只编新的
        self.add_skill(skill_id, skill_map[skill_id])
```

## skill index

> **Chroma 向量数据库在磁盘上的持久化目录**。

启动时：

```python
vector_store = ChromaVectorStore(persist_dir=".skills_index")
#                              ↑ 这个目录
skills_col = vector_store.get_or_create_collection("skills")
self.indexer = SkillIndexer(encoder=self.encoder, collection=skills_col)
self.retriever = SkillRetriever(encoder=self.encoder, collection=skills_col)
```

`.skills_index/` 目录里存的是：

```
.skills_index/
  └── chroma.sqlite3          ← 每个技能 name+desc+content → embedding 的映射表
  └── f954cc7f-.../
      ├── data_level0.bin      ← 所有 skill 的 embedding 数值
      ├── length.bin           ← 每个向量包含多少个 float
      └── ...
```

**作用就一个：找出新增或者消失的skills，避免每次启动重新编码全部技能。**

### skill id

`skill_id` 就是 **skill 的 name**：因为`skill name`本身不复杂且唯一，因此直接用来当skill_id了

```python
# skill_loader.py:242
skill_map[skill.name] = entry    # 用 name 当 dict 的 key
```

这个 name 来自 skill 文件 frontmatter 里的 `name` 字段，如果没有则用父目录名：

```python
# skill_loader.py:139
name = frontmatter.get('name', parent_dir_name)
```

然后 `sync()` 拿这个 name 当 Chroma 的文档 ID：

### 新增skill

> ```python
> def sync(self, skill_map):
>     # 文件系统里所有 skill 的 ID 集合
>     fs_ids = set(skill_map.keys())       # {"csv_to_md", "chart_gen", "new_skill"}
> 
>     # Chroma 里所有 skill 的 ID 集合
>     existing = self.collection.get()
>     db_ids = set(existing.ids)           # {"csv_to_md", "chart_gen"}
> 
>     # 差集：在文件系统但不在 Chroma → 新的，编码
>     to_add = fs_ids - db_ids             # {"new_skill"}
> 
>     # 差集：在 Chroma 但不在文件系统 → 删了，标记失效，之后代码会自动无视这些skill
>     to_deactivate = db_ids - fs_ids      # 空
> ```

```
第一次启动:
  load_all_skills() → 100 个 skill
  → 每个 skill 编码成 embedding → 存入 .skills_index/
  → 耗时 30 秒

第二次启动:
  sync() → 发现文件系统和 Chroma 一致 → 直接跳过
  → 耗时 < 1 秒

新增一个 skill 后重启:
  sync() → 发现 1 个新 skill → 只编这一个 → 插入 Chroma
  → 耗时 0.3 秒
```

### 删除skills

> 标记软删除+阈值硬删除

`to_deactivate = db_ids - fs_ids` 查出来后，走的**软删除**：

```python
def deactivate_skill(self, skill_id):
    # 不删，只是打个 inactive 标签
    self.collection.update(
        ids=[skill_id],
        metadatas=[{"active": False}],   ← 标记为非活跃
    )
```

所以检索时 Chroma 会跳过它：

```python
# SkillRetriever.retrieve()
results = self.collection.query(
    where={"active": True},    ← 只搜活跃的
)
```

**物理上向量还在 `data_level0.bin` 里占着位置**，只是打了 `active: False` 的标签不参与搜索。如果 inactive 占比超过阈值（`SKILL_INACTIVE_CLEANUP_THRESHOLD`）

```python
self.remove_skill(mid)
```

自动批量调 `remove_skill()` 物理上进行**硬删除**。

> 为什么要这样，而不是一开始就直接删除？
>
> **直接硬删除的问题：** skill变化是比较平常，用户误删一个 skill 文件 → Chroma 里对应的向量立即消失 → 要找回只能重新编码。文件系统删除是不可逆的日常操作（手滑、重构目录），但不应该等于永久丢失向量。
>
> **方案两个好处：**
>
> 1. **日常操作安全** — 单次误删只是打 inactive，向量还在。用户重新创建同名文件，`sync()` 自动恢复。
> 2. **垃圾清理自动** — 阈值触发时才真正物理删除。这时候 inactive 已经积累到 30%，说明不是手滑，是真的不需要了。

## 文件结构

```
skills/
├── __init__.py
├── frontmatter.py       # 已有：frontmatter 解析
├── skill_loader.py      # 已有：技能加载
├── skill_indexer.py     # 新增：Chroma 索引构建
├── skill_retriever.py   # 新增：向量检索
├── skill_reranker.py    # 新增：精排打分
├── skill_router.py      # 新增：编排层
├── param_mapper.py      # 新增：参数提取
├── skill_format.py      # 新增：struct 格式化等共用函数
└── skills.py            # 已有：旧版 SkillManager（保留不动）

type/
└── skills_types.py      # 已有 + 新增 RouteResult, RankedSkill, ParamDef
```

## 依赖

- `chromadb` — 向量存储与检索
- `torch` + `transformers` — 模型推理
- 模型文件（从 HuggingFace 下载）：
  - `pipizhao/SkillRouter-Embedding-0.6B`
  - `pipizhao/SkillRouter-Reranker-0.6B`

## 类型定义补充

```python
@dataclass
class ParamDef:
    name: str
    type: str          # "string" | "number" | "boolean" | "file"
    required: bool = False
    description: str = ""

@dataclass
class RankedSkill:
    skill_id: str
    name: str
    score: float

@dataclass
class RouteResult:
    skill: SkillEntry
    params: Dict[str, Any]
    candidates: List[RankedSkill]
    score: float
```

在 `SkillPackageInfo` 中新增字段：
```python
params: List[ParamDef] = field(default_factory=list)
```

## 扩展

分类 Skills Router

将内置Skills分类多类：

```
数据处理（CSV 导入/导出、Excel 操作、数据清洗、数据转换…）
文档生成（Markdown 格式转换、PDF 生成、PPT 制作…）
代码开发（代码审查、重构、测试生成、Git 操作…）
网络请求（API 调用、网页抓取、Webhook…）
系统工具（文件操作、环境变量、进程管理…）
```

然后给每一个类别添加`metadata:(name description...)`

然后`Embedding-based Category Router`

```
每个类别写一段 description（不需要 LLM 参与）:
  数据处理: "处理表格数据、CSV、Excel、数据清洗和格式转换"
  数据可视化: "图表绘制、数据展示、报表生成和可视化分析"
  文档生成: "Markdown、PDF、PPT 文档的制作和格式转换"

用户 query 编码 → 跟每个类别的 description 做 cosine 相似度
  "统计销售数据并生成图表"
  → 数据处理:    0.87  ← 命中
  → 数据可视化:  0.82  ← 命中
  → 文档生成:    0.34  ← 不匹配

选取 top-2 类别 → 锁定该类别下的 skill 池 → 向量检索 → 重排序
```

