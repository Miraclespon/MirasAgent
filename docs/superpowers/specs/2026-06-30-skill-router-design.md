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
3. `collection.query(query_embeddings, n_results=50, where={"active": True})`
4. 返回 top-50 candidates（含 distance + metadata）

### 3. SkillReranker

**职责**：用 0.6B Causal LM 对候选逐个打分重排。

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

## 新增依赖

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
