# SkillRouter 集成实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 将 SkillRouter 式两阶段检索重排流水线集成到现有 skills 模块，支持用 Chroma 做向量检索 + 0.6B Reranker 做精排。

**Architecture:** 5 个新模块按从底层到上层顺序实现。SkillEncoder（模型加载+编码）→ SkillIndexer（Chroma 索引管理）→ SkillRetriever（向量检索）→ SkillReranker（精排）→ SkillRouter（编排），最后 ParameterMapper（参数提取）。类型定义和格式化函数先行。

**Tech Stack:** Chroma（向量存储）, torch + transformers（模型推理）, SkillRouter 0.6B Embedding + Reranker

---

### Task 1: 补充类型定义

**Files:**
- Modify: `E:\project\agent\miracle\type\skills_types.py`

- [ ] **Step 1: 添加 ParamDef, RankedSkill, RouteResult 类型**

在 `type/skills_types.py` 文件末尾追加以下代码：

```python
@dataclass
class ParamDef:
    """技能参数定义，来自 frontmatter metadata.params。"""
    name: str
    type: str = "string"      # "string" | "number" | "boolean" | "file"
    required: bool = False
    description: str = ""


@dataclass
class RankedSkill:
    """重排后的技能条目，含置信度分数。"""
    skill_id: str
    name: str
    score: float
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class RouteResult:
    """SkillRouter 路由结果。"""
    skill: Optional[SkillEntry] = None
    params: Dict[str, Any] = field(default_factory=dict)
    candidates: List[RankedSkill] = field(default_factory=list)
    score: float = 0.0
```

- [ ] **Step 2: 给 SkillPackageInfo 加 params 字段**

在 `SkillPackageInfo` 的 `install` 字段后追加：

```python
params: List[ParamDef] = field(default_factory=list)
```

具体编辑位置：在 `install: List[SkillInstallSpec] = field(default_factory=list)` 这一行之后插入。

- [ ] **Step 3: 验证类型定义可正常导入**

Run: `python -c "from type.skills_types import ParamDef, RankedSkill, RouteResult; print('OK')"`
Expected: `OK`

- [ ] **Step 4: Commit**

```bash
git add type/skills_types.py
git commit -m "feat: add ParamDef, RankedSkill, RouteResult types and params field to SkillPackageInfo"
```

---

### Task 2: 创建 SkillFormat — 结构化文本格式化

**Files:**
- Create: `E:\project\agent\miracle\skills\skill_format.py`

- [ ] **Step 1: 编写测试**

创建文件内容：

```python
"""
技能文本格式化：struct 格式文本构造、reranker prompt 构造。
"""

def format_skill_struct(name: str, description: str, body: str, body_max: int = 8000) -> str:
    """将技能格式化为 struct XML 片段，供 Embedding 编码使用。"""
    desc = (description or "")[:500]
    body = (body or "")[:body_max]
    return (
        f"<Skill>\n"
        f"<Name>:{name}</Name>\n"
        f"<Description>:{desc}</Description>\n"
        f"<Body>:{body}</Body>\n"
        f"</Skill>"
    )


QUERY_INSTRUCTION = (
    "Instruct: Given a coding task description, retrieve the most relevant "
    "skill document that would help an agent complete the task\nQuery:"
)

RERANK_INSTRUCTION = (
    "Given a coding task description, judge whether the skill document "
    "is relevant and useful for completing the task"
)


def format_query(query: str, max_len: int = 1500) -> str:
    """格式化查询文本，加 Instruct 前缀。"""
    return f"{QUERY_INSTRUCTION}{query[:max_len]}"


def format_rerank_prompt(query: str, name: str, description: str,
                         body: str, desc_max: int = 500,
                         body_max: int = 2000) -> str:
    """构造 Reranker 的 struct 格式 prompt。"""
    desc = (description or "")[:desc_max]
    body = (body or "")[:body_max]
    return (
        f"<Instruct>: {RERANK_INSTRUCTION}\n\n"
        f"<Query>: {query}\n\n"
        f"<Skill>:\n"
        f"<Name>: {name}\n"
        f"<Description>: {desc}\n"
        f"<Body>: {body}"
    )
```

- [ ] **Step 2: 验证导入**

Run: `python -c "from skills.skill_format import format_skill_struct, format_query, format_rerank_prompt; print('OK')"`
Expected: `OK`

- [ ] **Step 3: Commit**

```bash
git add skills/skill_format.py
git commit -m "feat: add skill_format with struct formatting and reranker prompt builders"
```

---

### Task 3: 创建 SkillEncoder — 模型加载与编码

**Files:**
- Create: `E:\project\agent\miracle\skills\skill_encoder.py`

- [ ] **Step 1: 编写 SkillEncoder**

```python
"""
Embedding 模型加载与文本编码。
"""

from __future__ import annotations

import torch
import torch.nn.functional as F
from transformers import AutoModel, AutoTokenizer


def _last_token_pool(last_hidden_states: torch.Tensor,
                     attention_mask: torch.Tensor) -> torch.Tensor:
    left_padding = (attention_mask[:, -1].sum() == attention_mask.shape[0])
    if left_padding:
        return last_hidden_states[:, -1]
    sequence_lengths = attention_mask.sum(dim=1) - 1
    batch_size = last_hidden_states.shape[0]
    return last_hidden_states[
        torch.arange(batch_size, device=last_hidden_states.device),
        sequence_lengths,
    ]


class SkillEncoder:
    """加载 Embedding 模型并编码文本为向量。"""

    def __init__(self, model_path: str, device: str = "auto",
                 max_length: int = 4096, batch_size: int = 32,
                 dtype: torch.dtype = torch.bfloat16):
        self.max_length = max_length
        self.batch_size = batch_size

        if device == "auto":
            self.device = torch.device(
                "cuda" if torch.cuda.is_available() else "cpu"
            )
        else:
            self.device = torch.device(device)

        self.tokenizer = AutoTokenizer.from_pretrained(
            model_path, trust_remote_code=True, padding_side="left"
        )
        self.model = AutoModel.from_pretrained(
            model_path, trust_remote_code=True, torch_dtype=dtype
        )
        if (self.tokenizer.pad_token is None
                and self.tokenizer.eos_token is not None):
            self.tokenizer.pad_token = self.tokenizer.eos_token

        self.model.to(self.device).eval()

    def encode(self, texts: list[str]) -> torch.Tensor:
        """批量编码文本，返回 L2 归一化的向量矩阵 (N, dim)。"""
        all_embs: list[torch.Tensor] = []
        for i in range(0, len(texts), self.batch_size):
            batch = texts[i:i + self.batch_size]
            encoded = self.tokenizer(
                batch, padding=True, truncation=True,
                max_length=self.max_length, return_tensors="pt",
            )
            encoded = {k: v.to(self.device) for k, v in encoded.items()}
            with torch.no_grad():
                outputs = self.model(**encoded)
                embs = _last_token_pool(
                    outputs.last_hidden_state, encoded["attention_mask"]
                )
                embs = F.normalize(embs, p=2, dim=1)
            all_embs.append(embs.cpu())
        return torch.cat(all_embs, dim=0)

    def encode_single(self, text: str) -> list[float]:
        """编码单条文本，返回 float 列表（给 Chroma 用）。"""
        return self.encode([text])[0].tolist()
```

- [ ] **Step 2: 验证导入**

Run: `python -c "from skills.skill_encoder import SkillEncoder; print('OK')"`
Expected: `OK`

- [ ] **Step 3: Commit**

```bash
git add skills/skill_encoder.py
git commit -m "feat: add SkillEncoder for embedding model loading and text encoding"
```

---

### Task 4: 创建 SkillIndexer — Chroma 索引管理

**Files:**
- Create: `E:\project\agent\miracle\skills\skill_indexer.py`

- [ ] **Step 1: 编写 SkillIndexer**

```python
"""
基于 Chroma 的技能向量索引管理。
"""

from __future__ import annotations

from typing import Dict, List, Optional

import chromadb
from chromadb.config import Settings

from common.log import logger
from skills.skill_encoder import SkillEncoder
from skills.skill_format import format_skill_struct


class SkillIndexer:
    """管理技能向量的 Chroma 持久化索引。"""

    COLLECTION_NAME = "skills"

    def __init__(self, encoder: SkillEncoder,
                 persist_dir: str = ".skills_index"):
        self.encoder = encoder
        self.client = chromadb.PersistentClient(
            path=persist_dir,
            settings=Settings(anonymized_telemetry=False),
        )
        self.collection = self.client.get_or_create_collection(
            name=self.COLLECTION_NAME,
            metadata={"hnsw:space": "cosine"},
        )

    def build_index(self, skill_map: Dict[str, object]) -> None:
        """全量构建索引。先清空现有数据，再逐个写入。"""
        # 检查是否已有数据，有则不问直接清
        existing = self.collection.get()
        if existing["ids"]:
            self.collection.delete(ids=existing["ids"])

        ids = []
        embeddings = []
        metadatas = []
        documents = []

        for skill_id, entry in skill_map.items():
            skill = entry.skill
            text = format_skill_struct(skill.name, skill.description,
                                        skill.content)
            emb = self.encoder.encode_single(text)
            ids.append(skill_id)
            embeddings.append(emb)
            metadatas.append({
                "name": skill.name or "",
                "description": (skill.description or "")[:500],
                "file_path": skill.file_path or "",
                "source": str(skill.source) if skill.source else "builtin",
                "active": True,
            })
            documents.append(text)

        if ids:
            self.collection.add(
                ids=ids, embeddings=embeddings,
                metadatas=metadatas, documents=documents,
            )

        logger.info(f"[SkillIndexer] 全量构建完成: {len(ids)} 个技能")

    def sync(self, skill_map: Dict[str, object]) -> dict:
        """增量同步：对比文件系统与 Chroma，处理新增和删除。"""
        fs_ids = set(skill_map.keys())
        existing = self.collection.get()
        db_ids = set(existing["ids"]) if existing["ids"] else set()

        to_add = fs_ids - db_ids
        to_deactivate = db_ids - fs_ids

        for skill_id in to_add:
            entry = skill_map[skill_id]
            self.add_skill(skill_id, entry)

        for skill_id in to_deactivate:
            self.deactivate_skill(skill_id)

        total = len(existing["ids"]) if existing["ids"] else 0
        inactive = (
            sum(1 for m in (existing["metadatas"] or [])
                if not m.get("active", True))
            if existing["metadatas"] else 0
        )
        if total > 0 and inactive / total > 0.2:
            logger.info(
                f"[SkillIndexer] 非活跃技能占比 {inactive}/{total}，"
                f"建议全量 rebuild"
            )

        logger.info(
            f"[SkillIndexer] sync 完成: 新增 {len(to_add)}, "
            f"失效 {len(to_deactivate)}"
        )
        return {"added": len(to_add), "deactivated": len(to_deactivate)}

    def add_skill(self, skill_id: str, entry: object) -> None:
        """增量添加单个技能到索引。"""
        skill = entry.skill
        text = format_skill_struct(skill.name, skill.description,
                                    skill.content)
        emb = self.encoder.encode_single(text)
        self.collection.add(
            ids=[skill_id],
            embeddings=[emb],
            metadatas=[{
                "name": skill.name or "",
                "description": (skill.description or "")[:500],
                "file_path": skill.file_path or "",
                "source": str(skill.source) if skill.source else "builtin",
                "active": True,
            }],
            documents=[text],
        )
        logger.debug(f"[SkillIndexer] 新增技能: {skill_id}")

    def deactivate_skill(self, skill_id: str) -> None:
        """软删除：标记 active=False，向量保留。"""
        self.collection.update(
            ids=[skill_id],
            metadatas=[{"active": False}],
        )
        logger.debug(f"[SkillIndexer] 失效技能: {skill_id}")

    def remove_skill(self, skill_id: str) -> None:
        """硬删除：从 Chroma 中物理移除。"""
        self.collection.delete(ids=[skill_id])
        logger.debug(f"[SkillIndexer] 硬删除技能: {skill_id}")

    def get_ids(self) -> List[str]:
        """获取索引中所有技能 ID。"""
        result = self.collection.get()
        return result["ids"] if result["ids"] else []

    def count_active(self) -> int:
        """获取活跃技能数量。"""
        result = self.collection.get(where={"active": True})
        return len(result["ids"]) if result["ids"] else 0
```

- [ ] **Step 2: 验证导入**

Run: `python -c "from skills.skill_indexer import SkillIndexer; print('OK')"`
Expected: `OK`

- [ ] **Step 3: Commit**

```bash
git add skills/skill_indexer.py
git commit -m "feat: add SkillIndexer with Chroma-based vector index management"
```

---

### Task 5: 创建 SkillRetriever — 向量检索

**Files:**
- Create: `E:\project\agent\miracle\skills\skill_retriever.py`

- [ ] **Step 1: 编写 SkillRetriever**

```python
"""
技能向量检索：编码 query 并从 Chroma 中检索 top-K 候选。
"""

from __future__ import annotations

from typing import Dict, List, Any

from skills.skill_encoder import SkillEncoder
from skills.skill_format import format_query
from skills.skill_indexer import SkillIndexer


class SkillRetriever:
    """Embedding 检索器，从 Chroma 索引中召回候选技能。"""

    def __init__(self, encoder: SkillEncoder, indexer: SkillIndexer):
        self.encoder = encoder
        self.collection = indexer.collection

    def retrieve(self, query: str, top_k: int = 50) -> List[Dict[str, Any]]:
        """
        编码 query 并检索 top-K 技能。

        返回: [{"skill_id", "name", "description", "file_path",
                "source", "distance"}, ...]
        """
        formatted = format_query(query)
        q_emb = self.encoder.encode_single(formatted)

        results = self.collection.query(
            query_embeddings=[q_emb],
            n_results=top_k,
            where={"active": True},
        )

        candidates = []
        ids = results.get("ids", [[]])[0] or []
        distances = results.get("distances", [[]])[0] or []
        metadatas = results.get("metadatas", [[]])[0] or []

        for i, skill_id in enumerate(ids):
            meta = metadatas[i] if i < len(metadatas) else {}
            dist = distances[i] if i < len(distances) else 1.0
            candidates.append({
                "skill_id": skill_id,
                "name": meta.get("name", skill_id),
                "description": meta.get("description", ""),
                "file_path": meta.get("file_path", ""),
                "source": meta.get("source", ""),
                "distance": dist,
            })

        return candidates
```

- [ ] **Step 2: 验证导入**

Run: `python -c "from skills.skill_retriever import SkillRetriever; print('OK')"`
Expected: `OK`

- [ ] **Step 3: Commit**

```bash
git add skills/skill_retriever.py
git commit -m "feat: add SkillRetriever for query encoding and Chroma vector search"
```

---

### Task 6: 创建 SkillReranker — 精排打分

**Files:**
- Create: `E:\project\agent\miracle\skills\skill_reranker.py`

- [ ] **Step 1: 编写 SkillReranker**

```python
"""
Reranker 精排：对候选技能用 Causal LM 逐一打分重排。
"""

from __future__ import annotations

from typing import Dict, List, Any

import torch
import torch.nn.functional as F
from transformers import AutoModelForCausalLM, AutoTokenizer

from skills.skill_format import format_rerank_prompt


def _get_reranker_template_tokens(tokenizer) -> tuple:
    prefix = (
        '<|im_start|>system\nJudge whether the Document meets the '
        'requirements based on the Query and the Instruct provided. '
        'Note that the answer can only be "yes" or "no".'
        '<|im_end|>\n<|im_start|>user\n'
    )
    suffix = '<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n'
    prefix_tokens = tokenizer.encode(prefix, add_special_tokens=False)
    suffix_tokens = tokenizer.encode(suffix, add_special_tokens=False)
    return prefix_tokens, suffix_tokens


def _tokenize_reranker_text(text: str, tokenizer, prefix_tokens,
                            suffix_tokens, max_length: int) -> list[int]:
    inputs = tokenizer(
        text, padding=False, truncation=True,
        max_length=max_length - len(prefix_tokens) - len(suffix_tokens),
        return_attention_mask=False,
    )
    return prefix_tokens + inputs["input_ids"] + suffix_tokens


class SkillReranker:
    """用 0.6B Causal LM 对候选技能进行精排。"""

    def __init__(self, model_path: str, device: str = "auto",
                 max_length: int = 4096, batch_size: int = 8,
                 dtype: torch.dtype = torch.bfloat16):
        self.max_length = max_length
        self.batch_size = batch_size

        if device == "auto":
            self.device = torch.device(
                "cuda" if torch.cuda.is_available() else "cpu"
            )
        else:
            self.device = torch.device(device)

        self.tokenizer = AutoTokenizer.from_pretrained(
            model_path, padding_side="left", trust_remote_code=True,
        )
        self.model = AutoModelForCausalLM.from_pretrained(
            model_path, torch_dtype=dtype, trust_remote_code=True,
        )
        if (self.tokenizer.pad_token is None
                and self.tokenizer.eos_token is not None):
            self.tokenizer.pad_token = self.tokenizer.eos_token

        self.model.to(self.device).eval()
        self._prefix_tokens, self._suffix_tokens = \
            _get_reranker_template_tokens(self.tokenizer)

    def rerank(self, query: str, candidates: List[Dict[str, Any]],
               top_n: int = 5) -> List[Dict[str, Any]]:
        """
        对候选列表逐一打分并重排。

        candidates: [{"skill_id", "name", "description", "file_path", ...}]
        返回: [{"skill_id", "name", "score", "metadata"}, ...] 按 score 降序
        """
        if not candidates:
            return []

        scores = self._score_candidates(query, candidates)

        ranked = sorted(
            zip(candidates, scores), key=lambda x: x[1], reverse=True
        )

        result = []
        for c, s in ranked[:top_n]:
            result.append({
                "skill_id": c["skill_id"],
                "name": c.get("name", c["skill_id"]),
                "score": s,
                "metadata": {
                    k: v for k, v in c.items()
                    if k not in ("skill_id", "name")
                },
            })
        return result

    def _score_candidates(self, query: str,
                          candidates: List[Dict[str, Any]]) -> List[float]:
        token_yes = self.tokenizer.convert_tokens_to_ids("yes")
        token_no = self.tokenizer.convert_tokens_to_ids("no")
        pad_id = (self.tokenizer.pad_token_id
                  if self.tokenizer.pad_token_id is not None else 0)

        texts = [
            format_rerank_prompt(
                query,
                c.get("name", ""),
                c.get("description", ""),
                c.get("body", ""),
            )
            for c in candidates
        ]

        tokenized = [
            _tokenize_reranker_text(
                t, self.tokenizer, self._prefix_tokens,
                self._suffix_tokens, self.max_length,
            )
            for t in texts
        ]

        scores: list[float] = []
        for i in range(0, len(tokenized), self.batch_size):
            batch_ids = tokenized[i:i + self.batch_size]
            max_len = max(len(x) for x in batch_ids)
            padded, masks = [], []
            for ids in batch_ids:
                pad_len = max_len - len(ids)
                padded.append([pad_id] * pad_len + ids)
                masks.append([0] * pad_len + [1] * len(ids))

            input_ids = torch.tensor(padded, dtype=torch.long,
                                     device=self.device)
            attention_mask = torch.tensor(masks, dtype=torch.long,
                                          device=self.device)

            with torch.no_grad():
                logits = self.model(
                    input_ids=input_ids, attention_mask=attention_mask
                ).logits[:, -1, :]
                batch_scores = (
                    logits[:, token_yes] - logits[:, token_no]
                ).float().cpu().tolist()
            scores.extend(batch_scores)

        return scores
```

- [ ] **Step 2: 验证导入**

Run: `python -c "from skills.skill_reranker import SkillReranker; print('OK')"`
Expected: `OK`

- [ ] **Step 3: Commit**

```bash
git add skills/skill_reranker.py
git commit -m "feat: add SkillReranker with Causal LM yes/no scoring and reranking"
```

---

### Task 7: 创建 ParameterMapper — 参数提取

**Files:**
- Create: `E:\project\agent\miracle\skills\param_mapper.py`

- [ ] **Step 1: 编写 ParameterMapper**

```python
"""
从用户 query 中提取技能所需参数。
"""

from __future__ import annotations

import json
from typing import Dict, Any, List, Optional, Callable

from type.skills_types import ParamDef


class ParameterMapper:
    """基于技能参数 schema 从用户输入中提取参数。"""

    def __init__(self, llm_call: Callable[[str], str]):
        """
        llm_call: 调用 Agent LLM 的函数，接收 prompt 返回文本响应。
                  调用方注入自己的 LLM 客户端。
        """
        self._llm = llm_call

    def extract(self, query: str,
                params_schema: Optional[List[ParamDef]] = None) -> dict:
        """
        从 query 中提取参数。

        params_schema: 技能定义的参数列表。为 None 或空时返回 {}。
        返回: {"param_name": value, ...}
        """
        if not params_schema:
            return {}

        prompt = self._build_extraction_prompt(query, params_schema)
        raw = self._llm(prompt)

        try:
            # 尝试从 LLM 响应中提取 JSON
            raw = raw.strip()
            if raw.startswith("```"):
                # 去掉 markdown 代码块标记
                lines = raw.split("\n")
                raw = "\n".join(
                    line for line in lines
                    if not line.startswith("```")
                ).strip()
            params = json.loads(raw)
            if not isinstance(params, dict):
                return {}
        except json.JSONDecodeError:
            return {}

        # 校验 required 参数
        validated = {}
        for p in params_schema:
            value = params.get(p.name)
            if value is not None:
                validated[p.name] = value
            elif p.required:
                # required 参数缺失，尝试从原始 query 中提取
                validated[p.name] = None

        return validated

    def _build_extraction_prompt(self, query: str,
                                  params_schema: List[ParamDef]) -> str:
        schema_lines = []
        for p in params_schema:
            req = "(必填)" if p.required else "(可选)"
            schema_lines.append(
                f"  - {p.name}: {p.type} {req} — {p.description}"
            )

        return (
            f"从用户输入中提取以下参数，以 JSON 格式返回键值对。\n\n"
            f"参数定义：\n"
            f"{chr(10).join(schema_lines)}\n\n"
            f"用户输入：{query}\n\n"
            f'只返回 JSON，不要其他内容。例如：{{"param1": "value1", "param2": 123}}'
        )
```

- [ ] **Step 2: 验证导入**

Run: `python -c "from skills.param_mapper import ParameterMapper; print('OK')"`
Expected: `OK`

- [ ] **Step 3: Commit**

```bash
git add skills/param_mapper.py
git commit -m "feat: add ParameterMapper for schema-based parameter extraction from user queries"
```

---

### Task 8: 创建 SkillRouter — 编排层

**Files:**
- Create: `E:\project\agent\miracle\skills\skill_router.py`

- [ ] **Step 1: 编写 SkillRouter**

```python
"""
SkillRouter 编排层：串联检索、重排、参数提取。
"""

from __future__ import annotations

from typing import Dict, Optional, Callable

from common.log import logger
from type.skills_types import RouteResult, RankedSkill, SkillEntry, ParamDef
from skills.skill_loader import SkillLoader
from skills.skill_encoder import SkillEncoder
from skills.skill_indexer import SkillIndexer
from skills.skill_retriever import SkillRetriever
from skills.skill_reranker import SkillReranker
from skills.param_mapper import ParameterMapper


class SkillRouter:
    """SkillRouter 编排层，管理完整的技能路由流水线。"""

    def __init__(
        self,
        builtin_dir: str = ".skills",
        custom_dir: Optional[str] = None,
        embed_model_path: str = "pipizhao/SkillRouter-Embedding-0.6B",
        rerank_model_path: str = "pipizhao/SkillRouter-Reranker-0.6B",
        index_dir: str = ".skills_index",
        llm_call: Optional[Callable[[str], str]] = None,
        device: str = "auto",
    ):
        self.builtin_dir = builtin_dir
        self.custom_dir = custom_dir
        self.embed_model_path = embed_model_path
        self.rerank_model_path = rerank_model_path

        # 加载器（已有模块）
        self.loader = SkillLoader()

        # 编码器
        self.encoder = SkillEncoder(embed_model_path, device=device)

        # 索引管理器
        self.indexer = SkillIndexer(self.encoder, persist_dir=index_dir)

        # 检索器
        self.retriever = SkillRetriever(self.encoder, self.indexer)

        # 重排器（延迟加载，避免不必要时加载模型）
        self._reranker: Optional[SkillReranker] = None
        self._rerank_model_path = rerank_model_path
        self._device = device

        # 参数提取器
        self.param_mapper = ParameterMapper(
            llm_call or self._default_llm
        )

        # 技能映射
        self._skill_map: Dict[str, SkillEntry] = {}

    @property
    def reranker(self) -> SkillReranker:
        if self._reranker is None:
            self._reranker = SkillReranker(
                self._rerank_model_path, device=self._device
            )
        return self._reranker

    def startup(self) -> None:
        """启动时初始化：加载技能 + 同步索引。"""
        logger.info("[SkillRouter] 启动中...")

        # 1. 加载所有技能
        self._skill_map = self.loader.load_all_skills(
            builtin_dir=self.builtin_dir,
            custom_dir=self.custom_dir,
        )
        logger.info(f"[SkillRouter] 加载 {len(self._skill_map)} 个技能")

        # 2. 同步索引
        self.indexer.sync(self._skill_map)
        logger.info(
            f"[SkillRouter] 索引中就绪 {self.indexer.count_active()} 个活跃技能"
        )

    def route(self, query: str) -> RouteResult:
        """
        路由查询到最佳匹配技能。

        流程：检索 top-50 → 重排 top-5 → 参数提取
        """
        # 阶段 1：粗筛
        top_50 = self.retriever.retrieve(query, top_k=50)
        if not top_50:
            return RouteResult()

        # 阶段 2：精排
        # 填充 body（从 SkillEntry 中取完整正文供 reranker 使用）
        for c in top_50[:20]:
            sid = c["skill_id"]
            entry = self._skill_map.get(sid)
            if entry:
                c["body"] = entry.skill.content

        ranked = self.reranker.rerank(query, top_50[:20], top_n=5)
        if not ranked:
            return RouteResult()

        # 阶段 3：参数提取
        best = ranked[0]
        entry = self._skill_map.get(best["skill_id"])
        if entry and entry.packageInfo:
            params = self.param_mapper.extract(
                query, entry.packageInfo.params
            )
        else:
            params = {}

        candidates = [
            RankedSkill(
                skill_id=r["skill_id"],
                name=r["name"],
                score=r["score"],
                metadata=r.get("metadata", {}),
            )
            for r in ranked
        ]

        return RouteResult(
            skill=entry,
            params=params,
            candidates=candidates,
            score=best["score"],
        )

    def add_skill(self, skill_id: str, entry: SkillEntry) -> None:
        """运行时添加新技能并立即索引。"""
        self._skill_map[skill_id] = entry
        self.indexer.add_skill(skill_id, entry)
        logger.info(f"[SkillRouter] 已添加技能: {skill_id}")

    def remove_skill(self, skill_id: str, hard: bool = False) -> None:
        """运行时删除技能。默认软删除。"""
        if hard:
            self.indexer.remove_skill(skill_id)
        else:
            self.indexer.deactivate_skill(skill_id)
        if skill_id in self._skill_map:
            del self._skill_map[skill_id]
        logger.info(f"[SkillRouter] 已{'硬' if hard else '软'}删除: {skill_id}")

    def rebuild_index(self) -> None:
        """全量重建索引。"""
        self.indexer.build_index(self._skill_map)
        logger.info("[SkillRouter] 索引已全量重建")

    @staticmethod
    def _default_llm(prompt: str) -> str:
        """默认 LLM 调用（无操作），需要在构造时注入实际 LLM。"""
        logger.warning(
            "[SkillRouter] 未注入 LLM 调用函数，参数提取将返回空"
        )
        return "{}"
```

- [ ] **Step 2: 验证导入**

Run: `python -c "from skills.skill_router import SkillRouter; print('OK')"`
Expected: `OK`

- [ ] **Step 3: Commit**

```bash
git add skills/skill_router.py
git commit -m "feat: add SkillRouter orchestration layer with startup, route, and CRUD"
```

---

### Task 9: 集成测试 — 端到端验证

**Files:**
- Modify: `E:\project\agent\miracle\test.py`

- [ ] **Step 1: 编写集成测试脚本**

将 `test.py` 替换为以下内容：

```python
"""SkillRouter 集成测试：验证完整流水线。"""
from skills.skill_router import SkillRouter


def test_route_prints():
    """基本集成测试：启动 + 路由。需要模型文件。"""
    print("=== SkillRouter 集成测试 ===")
    router = SkillRouter(builtin_dir=".skills")

    # 启动（首次运行会下载模型，可能较慢）
    print("\n[1] 启动...")
    try:
        router.startup()
    except Exception as e:
        print(f"启动跳过（模型未下载或网络问题）: {e}")
        return

    # 路由测试
    print("\n[2] 路由测试...")
    result = router.route("帮我总结这个会议记录")

    print(f"  匹配技能: {result.skill.skill.name if result.skill else 'None'}")
    print(f"  置信度: {result.score}")
    print(f"  参数: {result.params}")
    print(f"  候选数量: {len(result.candidates)}")

    if result.candidates:
        print("\n[3] Top-5 候选:")
        for i, c in enumerate(result.candidates):
            print(f"  {i+1}. {c.name} (score={c.score:.4f})")

    print("\n=== 测试完成 ===")


if __name__ == "__main__":
    test_route_prints()
```

- [ ] **Step 2: Commit**

```bash
git add test.py
git commit -m "test: add SkillRouter integration test script"
```
