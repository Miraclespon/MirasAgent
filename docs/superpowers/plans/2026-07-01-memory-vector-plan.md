# 长期记忆向量化 + 向量数据库抽象层 实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 抽离 Chroma 为独立 `vector_store/` 模块，重构 `memory/` 为四类隔离的向量记忆系统，将上下文压缩迁移到 `compact/`

**Architecture:** 三层推进 — 先建 `vector_store/` 基座（无上游依赖），再迁 `compact/`（纯文件移动），最后在 `memory/` 上构建写入/检索/淘汰/蒸馏四个新组件并改造 `skills/` 的注入方式

**Tech Stack:** chromadb, Python 3.12, dataclasses, abc, numpy (JSON store 余弦相似度)

---

## Task 1: vector_store/base.py — 抽象基类 + 类型定义

**Files:**
- Create: `vector_store/__init__.py`
- Create: `vector_store/base.py`

- [ ] **Step 1: 创建 `vector_store/__init__.py`**

```python
"""向量数据库抽象层 — 为 skill、memory 等模块提供统一的向量存储接口。"""

from vector_store.base import VectorStore, VectorCollection, QueryResult, MetaValue, Metadata

__all__ = ["VectorStore", "VectorCollection", "QueryResult", "MetaValue", "Metadata"]
```

- [ ] **Step 2: 创建 `vector_store/base.py` 类型定义和抽象基类**

```python
"""向量存储抽象基类 — 定义 VectorStore / VectorCollection 接口。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional

# Chroma 兼容 + JSON 可序列化的 metadata 值类型
MetaValue = str | int | float | bool
Metadata = dict[str, MetaValue]


@dataclass
class QueryResult:
    """向量查询结果，统一包装 Chroma / JSON 等后端的返回格式。"""
    ids: list[str]
    documents: list[str] | None = None
    metadatas: list[Metadata] | None = None
    embeddings: list[list[float]] | None = None
    distances: list[float] | None = None


class VectorCollection(ABC):
    """单个向量集合的操作接口。每个 collection 内有独立的向量空间。"""

    name: str
    metric: str  # "cosine" | "euclidean"

    @abstractmethod
    def add(
        self,
        ids: list[str],
        embeddings: list[list[float]],
        documents: list[str],
        metadatas: list[Metadata] | None = None,
    ) -> None:
        """批量添加向量条目。ids / embeddings / documents 长度必须一致。"""
        ...

    @abstractmethod
    def query(
        self,
        query_embedding: list[float],
        n_results: int = 10,
        where: Metadata | None = None,
    ) -> QueryResult:
        """按余弦相似度检索 top-n。where 为 metadata 过滤条件（Chroma 兼容语法）。"""
        ...

    @abstractmethod
    def get(self, where: Metadata | None = None) -> QueryResult:
        """获取集合中匹配条件的全部条目，不传 where 则获取所有。"""
        ...

    @abstractmethod
    def update(
        self,
        ids: list[str],
        metadatas: list[Metadata] | None = None,
        documents: list[str] | None = None,
    ) -> None:
        """更新指定条目的 metadata 和/或 document。"""
        ...

    @abstractmethod
    def delete(self, ids: list[str]) -> None:
        """按 id 列表删除条目。"""
        ...

    @abstractmethod
    def count(self, where: Metadata | None = None) -> int:
        """返回集合中匹配条件的条目数。"""
        ...


class VectorStore(ABC):
    """向量存储实例，管理多个 VectorCollection 的生命周期。"""

    @abstractmethod
    def get_or_create_collection(
        self, name: str, metric: str = "cosine"
    ) -> VectorCollection:
        """获取或创建指定名称的 collection。metric 可选 cosine / euclidean。"""
        ...

    @abstractmethod
    def delete_collection(self, name: str) -> None:
        """删除指定 collection。"""
        ...

    @abstractmethod
    def list_collections(self) -> list[str]:
        """列出所有 collection 名称。"""
        ...
```

- [ ] **Step 3: 验证 Python 语法**

Run: `python -c "from vector_store.base import VectorStore, VectorCollection, QueryResult, MetaValue, Metadata; print('OK')"`

- [ ] **Step 4: Commit**

```bash
git add vector_store/__init__.py vector_store/base.py
git commit -m "feat: add vector_store abstract base classes and types"
```

---

## Task 2: vector_store/chroma_store.py — Chroma 实现

**Files:**
- Create: `vector_store/chroma_store.py`

- [ ] **Step 1: 创建 ChromaVectorCollection 和 ChromaVectorStore**

```python
"""Chroma 向量存储实现 — 封装 chromadb.PersistentClient。"""

from __future__ import annotations

from typing import Optional

import chromadb
from chromadb.config import Settings

from vector_store.base import (
    VectorStore, VectorCollection, QueryResult, Metadata,
)


class ChromaVectorCollection(VectorCollection):
    """包装 chromadb Collection 的标准接口。"""

    def __init__(self, chroma_collection, name: str, metric: str = "cosine"):
        self._col = chroma_collection
        self.name = name
        self.metric = metric

    def add(
        self, ids: list[str], embeddings: list[list[float]],
        documents: list[str], metadatas: list[Metadata] | None = None,
    ) -> None:
        self._col.add(ids=ids, embeddings=embeddings,
                      documents=documents, metadatas=metadatas)

    def query(
        self, query_embedding: list[float], n_results: int = 10,
        where: Metadata | None = None,
    ) -> QueryResult:
        kwargs = {"query_embeddings": [query_embedding], "n_results": n_results}
        if where is not None:
            kwargs["where"] = where
        result = self._col.query(**kwargs)
        return QueryResult(
            ids=result.get("ids", [[]])[0] or [],
            documents=result.get("documents", [[]])[0],
            metadatas=result.get("metadatas", [[]])[0],
            embeddings=None,
            distances=result.get("distances", [[]])[0],
        )

    def get(self, where: Metadata | None = None) -> QueryResult:
        kwargs = {}
        if where is not None:
            kwargs["where"] = where
        result = self._col.get(**kwargs)
        return QueryResult(
            ids=result.get("ids") or [],
            documents=result.get("documents"),
            metadatas=result.get("metadatas"),
            embeddings=result.get("embeddings"),
            distances=None,
        )

    def update(
        self, ids: list[str], metadatas: list[Metadata] | None = None,
        documents: list[str] | None = None,
    ) -> None:
        kwargs = {"ids": ids}
        if metadatas is not None:
            kwargs["metadatas"] = metadatas
        if documents is not None:
            kwargs["documents"] = documents
        self._col.update(**kwargs)

    def delete(self, ids: list[str]) -> None:
        self._col.delete(ids=ids)

    def count(self, where: Metadata | None = None) -> int:
        kwargs = {}
        if where is not None:
            kwargs["where"] = where
        result = self._col.get(**kwargs)
        return len(result["ids"]) if result["ids"] else 0


class ChromaVectorStore(VectorStore):
    """基于 chromadb.PersistentClient 的向量存储实例。

    persist_dir — Chroma 持久化目录路径
    """

    def __init__(self, persist_dir: str = ".chroma_index"):
        self._client = chromadb.PersistentClient(
            path=persist_dir,
            settings=Settings(anonymized_telemetry=False),
        )

    def get_or_create_collection(
        self, name: str, metric: str = "cosine"
    ) -> ChromaVectorCollection:
        chroma_col = self._client.get_or_create_collection(
            name=name,
            metadata={"hnsw:space": metric},
        )
        return ChromaVectorCollection(chroma_col, name=name, metric=metric)

    def delete_collection(self, name: str) -> None:
        try:
            self._client.delete_collection(name)
        except Exception:
            pass

    def list_collections(self) -> list[str]:
        return [c.name for c in self._client.list_collections()]
```

- [ ] **Step 2: 验证导入和基本操作**

Run:
```bash
python -c "
from vector_store.chroma_store import ChromaVectorStore
store = ChromaVectorStore(persist_dir='.test_chroma')
col = store.get_or_create_collection('test')
col.add(ids=['1'], embeddings=[[0.1, 0.2, 0.3]], documents=['hello'])
print(col.count())  # expect 1
result = col.query(query_embedding=[0.1, 0.2, 0.3], n_results=1)
print(result.ids, result.documents)
col.delete(['1'])
print(col.count())  # expect 0
store.delete_collection('test')
print('OK')
"
```

- [ ] **Step 3: Commit**

```bash
git add vector_store/chroma_store.py
git commit -m "feat: add ChromaVectorStore and ChromaVectorCollection"
```

---

## Task 3: vector_store/json_store.py — 本地 JSON 实现

**Files:**
- Create: `vector_store/json_store.py`

- [ ] **Step 1: 创建 JSONVectorCollection 和 JSONVectorStore**

```python
"""本地 JSON 向量存储实现 — 适用于记忆系统的轻量模式 A。"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Optional

from vector_store.base import (
    VectorStore, VectorCollection, QueryResult, Metadata,
)


def _cosine_similarity(a: list[float], b: list[float]) -> float:
    """纯 Python 余弦相似度计算。"""
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(x * x for x in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


class JSONVectorCollection(VectorCollection):
    """基于单个 index.json 文件的向量集合。

    每个 collection 对应一个 .json 文件，结构为：
    {"entries": [{"id": str, "embedding": [float], "document": str, "metadata": dict}]}
    """

    def __init__(self, file_path: str, name: str, metric: str = "cosine"):
        self._path = Path(file_path)
        self.name = name
        self.metric = metric
        self._ensure_file()

    def _ensure_file(self):
        if not self._path.exists():
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text('{"entries": []}', encoding="utf-8")

    def _load(self) -> list[dict]:
        data = json.loads(self._path.read_text(encoding="utf-8"))
        return data.get("entries", [])

    def _save(self, entries: list[dict]):
        self._path.write_text(
            json.dumps({"entries": entries}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def add(
        self, ids: list[str], embeddings: list[list[float]],
        documents: list[str], metadatas: list[Metadata] | None = None,
    ) -> None:
        entries = self._load()
        existing_ids = {e["id"] for e in entries}
        for i, eid in enumerate(ids):
            if eid in existing_ids:
                continue
            entries.append({
                "id": eid,
                "embedding": embeddings[i],
                "document": documents[i],
                "metadata": metadatas[i] if metadatas else {},
            })
        self._save(entries)

    def query(
        self, query_embedding: list[float], n_results: int = 10,
        where: Metadata | None = None,
    ) -> QueryResult:
        entries = self._load()
        if where is not None:
            entries = [e for e in entries
                       if all(e.get("metadata", {}).get(k) == v for k, v in where.items())]
        scored = []
        for entry in entries:
            sim = _cosine_similarity(query_embedding, entry["embedding"])
            scored.append((sim, entry))
        scored.sort(key=lambda x: x[0], reverse=True)
        top = scored[:n_results]
        return QueryResult(
            ids=[e["id"] for _, e in top],
            documents=[e["document"] for _, e in top],
            metadatas=[e.get("metadata") for _, e in top],
            embeddings=[e["embedding"] for _, e in top],
            distances=[1.0 - s for s, _ in top],
        )

    def get(self, where: Metadata | None = None) -> QueryResult:
        entries = self._load()
        if where is not None:
            entries = [e for e in entries
                       if all(e.get("metadata", {}).get(k) == v for k, v in where.items())]
        return QueryResult(
            ids=[e["id"] for e in entries],
            documents=[e["document"] for e in entries],
            metadatas=[e.get("metadata") for e in entries],
            embeddings=[e["embedding"] for e in entries],
            distances=None,
        )

    def update(
        self, ids: list[str], metadatas: list[Metadata] | None = None,
        documents: list[str] | None = None,
    ) -> None:
        entries = self._load()
        for entry in entries:
            if entry["id"] in ids:
                idx = ids.index(entry["id"])
                if metadatas and idx < len(metadatas):
                    entry["metadata"] = metadatas[idx]
                if documents and idx < len(documents):
                    entry["document"] = documents[idx]
        self._save(entries)

    def delete(self, ids: list[str]) -> None:
        entries = self._load()
        self._save([e for e in entries if e["id"] not in ids])

    def count(self, where: Metadata | None = None) -> int:
        entries = self._load()
        if where is not None:
            entries = [e for e in entries
                       if all(e.get("metadata", {}).get(k) == v for k, v in where.items())]
        return len(entries)


class JSONVectorStore(VectorStore):
    """基于本地 JSON 文件的向量存储实例。

    每个 collection 对应 base_dir 下的一个 {name}/index.json 文件。
    """

    def __init__(self, base_dir: str = ".json_vectors"):
        self._base = Path(base_dir)

    def _collection_path(self, name: str) -> str:
        return str(self._base / name / "index.json")

    def get_or_create_collection(
        self, name: str, metric: str = "cosine"
    ) -> JSONVectorCollection:
        return JSONVectorCollection(
            file_path=self._collection_path(name),
            name=name, metric=metric,
        )

    def delete_collection(self, name: str) -> None:
        import shutil
        col_dir = self._base / name
        if col_dir.exists():
            shutil.rmtree(col_dir)

    def list_collections(self) -> list[str]:
        if not self._base.exists():
            return []
        return [d.name for d in self._base.iterdir()
                if d.is_dir() and (d / "index.json").exists()]
```

- [ ] **Step 2: 验证基本操作**

Run:
```bash
python -c "
from vector_store.json_store import JSONVectorStore
store = JSONVectorStore(base_dir='.test_json')
col = store.get_or_create_collection('test')
col.add(ids=['1'], embeddings=[[0.1, 0.2, 0.3]], documents=['hello world'])
print(col.count())  # 1
result = col.query(query_embedding=[0.1, 0.2, 0.3], n_results=1)
print(result.ids, result.documents)
col.delete(['1'])
print(col.count())  # 0
store.delete_collection('test')
print('OK')
"
```

- [ ] **Step 3: Commit**

```bash
git add vector_store/json_store.py
git commit -m "feat: add JSONVectorStore for lightweight local vector storage"
```

---

## Task 4: compact/ — 分离上下文压缩模块

**Files:**
- Create: `compact/__init__.py`
- Create: `compact/config.py`
- Move: `memory/micro_compact.py` → `compact/micro_compact.py`
- Move: `memory/summary_compact.py` → `compact/summary_compact.py`
- Move: `memory/pipeline.py` → `compact/pipeline.py`
- Modify: `compact/pipeline.py` (import 路径修正)

- [ ] **Step 1: 创建 `compact/__init__.py`**

```python
"""上下文压缩模块 — 管理 agent loop 中的对话窗口大小。"""

from compact.pipeline import ContextCompressor
from compact.micro_compact import tool_result_budget, write_transcript, estimate_size
from compact.summary_compact import summarize, build_compact_instruction

__all__ = [
    "ContextCompressor",
    "tool_result_budget", "write_transcript", "estimate_size",
    "summarize", "build_compact_instruction",
]
```

- [ ] **Step 2: 创建 `compact/config.py`**

从 `memory/config.py` 读取当前配置，只提压缩相关参数到 compact 专用配置。执行：

```bash
cd E:/project/agent/miracle
python -c "
import memory.config as mc
# 列出所有 compact 相关属性
attrs = [a for a in dir(mc) if a.isupper() and any(kw in a.lower() for kw in ['compact', 'tool', 'turn', 'token', 'retention', 'trim', 'reactive', 'persist', 'budget', 'text_limit'])]
for a in attrs:
    print(f'{a} = {getattr(mc, a)!r}')
"
```

创建 `compact/config.py`，将当前 `memory/config.py` 中以下参数迁入（复制，不删原文件），后续 Task 5 会清理 `memory/config.py`：

```python
"""上下文压缩配置 — 管理 L1/L2/L3 的预算、阈值和保留策略。"""
from pathlib import Path

WORKDIR = Path(__file__).parent.parent
TOOL_RESULT_BUDGET_BYTES = 200 * 1024    # L1 单工具输出预算
PERSIST_THRESHOLD = 30 * 1024           # L1 持久化阈值
PERSIST_PREVIEW_CHARS = 2000            # 持久化预览字符数
MAX_TOOL_RESULTS_BEFORE_L2 = 50         # L2 触发阈值
MAX_TURNS = 40                          # L3 最大轮次
TOKEN_RATIO = 0.8                       # L3 token 占比触发
RETENTION_RATIO = 0.3                   # L3 保留比例
MIN_TRIM_TURNS = 3                      # L3 最小修剪轮次
MIN_KEEP_TURNS = 2                      # L3 最少保留轮次
TRIM_TEXT_LIMIT = 80 * 1024             # L3 文本以字符计算的上限
MAX_REACTIVE_RETRIES = 3               # API 溢出应急重试次数
REACTIVE_KEEP_TURNS = 5                # 应急压缩保留轮次
```

- [ ] **Step 3: 移动三个文件并修正 import**

```bash
# 移动文件
git mv memory/micro_compact.py compact/micro_compact.py
git mv memory/summary_compact.py compact/summary_compact.py
git mv memory/pipeline.py compact/pipeline.py
```

修改 `compact/micro_compact.py` 的 import：
- `from memory.config import ...` → `from compact.config import ...`

修改 `compact/summary_compact.py` 的 import：
- `from memory.config import ...` → `from compact.config import ...`

修改 `compact/pipeline.py` 的 import：
- `from memory.micro_compact import ...` → `from compact.micro_compact import ...`
- `from memory.summary_compact import ...` → `from compact.summary_compact import ...`
- `from memory.config import ...` → `from compact.config import ...`

- [ ] **Step 4: 验证 compact 模块可导入**

Run: `python -c "from compact import ContextCompressor; print('OK')"`

- [ ] **Step 5: Commit**

```bash
git add compact/ memory/micro_compact.py memory/summary_compact.py memory/pipeline.py
git commit -m "refactor: extract compact module from memory/"
```

---

## Task 5: memory/config.py — 记忆系统配置

**Files:**
- Modify: `memory/config.py`

- [ ] **Step 1: 重写 `memory/config.py`**

保留 WORKDIR / MEMORY_DIR / MEMORY_INDEX / MEMORY_TYPES 等现有基础配置，裁掉 compact 相关参数（已迁到 `compact/config.py`），新增 `MemoryConfig` dataclass：

```python
"""记忆系统配置。"""

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path


class MemoryType(Enum):
    USER = "user"
    FEEDBACK = "feedback"
    PROJECT = "project"
    REFERENCE = "reference"

    def __str__(self) -> str:
        return self.value


# ---- 现有基础配置保留 ----
WORKDIR = Path(__file__).parent.parent
MEMORY_DIR = WORKDIR / ".memory"
MEMORY_INDEX = MEMORY_DIR / "MEMORY.md"
MEMORY_TYPES = [t.value for t in MemoryType]
CONSOLIDATE_THRESHOLD = 15

# ---- 新增 MemoryConfig ----

@dataclass
class MemoryConfig:
    # 路径
    memory_dir: str = str(MEMORY_DIR)

    # 写入
    per_category_md5_cache_size: int = 500

    # 检索
    top_k_per_category: int = 3
    final_top_n: int = 10
    relevance_weight: float = 0.5
    recency_weight: float = 0.3
    importance_weight: float = 0.2
    recency_half_life_days: float = 7.0
    evergreen_importance_boost: float = 1.5

    # 冲突抑制
    conflict_similarity_threshold: float = 0.85
    boost_factor: float = 1.2
    suppress_factor: float = 0.5

    # 淘汰
    per_category_cap: int = 50
    max_age_days: int = 60
    eviction_lru_batch: int = 5

    # 蒸馏
    distill_threshold: int = 15
    core_max_items: int = 50
```

- [ ] **Step 2: 验证**

Run: `python -c "from memory.config import MemoryConfig; c = MemoryConfig(); print(c.per_category_cap)"`
Expected: `50`

- [ ] **Step 3: Commit**

```bash
git add memory/config.py
git commit -m "refactor: add MemoryConfig dataclass, remove compact config"
```

---

## Task 6: memory/lock.py — 读写锁

**Files:**

- Create: `memory/lock.py`

- [ ] **Step 1: 创建 RWLock — 写优先防饥饿**

```python
"""读写锁 — 保护记忆系统的并发读写。

策略：
- 多读者共存
- 写者独占，有写者等待时阻塞新读者（防写饥饿）
- 读者可降级，但不可升级（防死锁）
- 所有 acquire 带 timeout
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager
from typing import Optional


class RWLock:
    """写优先读写锁。

    用法：
        rwlock = RWLock()

        with rwlock.read_lock(timeout=5.0):
            # 读操作

        with rwlock.write_lock(timeout=5.0):
            # 写操作
    """

    def __init__(self):
        self._readers = 0
        self._writers_waiting = 0
        self._write_owner = False
        self._cond = threading.Condition(threading.Lock())

    @contextmanager
    def read_lock(self, timeout: float | None = None):
        """获取读锁。多读者共享，有写者排队时阻塞。"""
        acquired = self._acquire_read(timeout)
        if not acquired:
            raise TimeoutError(f"RWLock read acquire timeout after {timeout}s")
        try:
            yield
        finally:
            self._release_read()

    @contextmanager
    def write_lock(self, timeout: float | None = None):
        """获取写锁。独占，等所有读者释放。"""
        acquired = self._acquire_write(timeout)
        if not acquired:
            raise TimeoutError(f"RWLock write acquire timeout after {timeout}s")
        try:
            yield
        finally:
            self._release_write()

    def _acquire_read(self, timeout: float | None) -> bool:
        deadline = (time.monotonic() + timeout) if timeout is not None else None
        with self._cond:
            while self._write_owner or self._writers_waiting > 0:
                if deadline is not None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return False
                    self._cond.wait(timeout=remaining)
                else:
                    self._cond.wait()
                # wait 返回后重新检查条件
            self._readers += 1
        return True

    def _release_read(self):
        with self._cond:
            self._readers -= 1
            if self._readers == 0:
                self._cond.notify_all()

    def _acquire_write(self, timeout: float | None) -> bool:
        deadline = (time.monotonic() + timeout) if timeout is not None else None
        with self._cond:
            self._writers_waiting += 1
            try:
                while self._write_owner or self._readers > 0:
                    if deadline is not None:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            return False
                        self._cond.wait(timeout=remaining)
                    else:
                        self._cond.wait()
                self._write_owner = True
            finally:
                self._writers_waiting -= 1
        return True

    def _release_write(self):
        with self._cond:
            self._write_owner = False
            self._cond.notify_all()
```

- [ ] **Step 2: 验证基本行为**

Run:
```bash
python -c "
import threading
from memory.lock import RWLock

rw = RWLock()
results = []

def reader(n):
    with rw.read_lock(timeout=3):
        results.append(f'r{n}')

def writer(n):
    with rw.write_lock(timeout=3):
        results.append(f'w{n}')

# 两个读者可同时
t1 = threading.Thread(target=reader, args=(1,))
t2 = threading.Thread(target=reader, args=(2,))
t1.start(); t2.start(); t1.join(); t2.join()
print('readers complete:', results)  # 两个 r 都出现

# 写者阻塞读者
results.clear()
t3 = threading.Thread(target=writer, args=(1,))
t4 = threading.Thread(target=reader, args=(3,))
t3.start()
import time; time.sleep(0.1)
t4.start()
t3.join(); t4.join()
print('writer blocks reader:', results)  # w1 在 r3 之前
print('OK')
"
```

- [ ] **Step 3: Commit**

```bash
git add memory/lock.py
git commit -m "feat: add RWLock with write-priority for memory concurrency"
```

---

## Task 7: memory/store.py — 改造文件 I/O

**Files:**

- Modify: `memory/store.py`

- [ ] **Step 1: 重构 store.py**

保留的方法（改造）：
- `write_memory_file(type, name_slug, description, body, time_str=None, timestamp=None) → path`
  - `type`: user/feedback/project/reference
  - `name_slug`: LLM 提取的 name 字段（已含 type 前缀如 `user_dataclass_prefer`）
  - `description`: 一行摘要
  - `body`: 正文 markdown
  - `time_str`: 自动生成（如 `2026年7月1号`），不传则用当前日期
  - `timestamp`: 自动生成（epoch float），不传则用当前时间
  - 返回相对路径，如 `user/user_dataclass_prefer.md`
- `read_memory_index() → dict` — 解析 MEMORY.md，返回 `{type: [entries]}`
- `read_memory_file(path) → str` — 读取文件全文
- `read_memory_frontmatter(path) → dict` — 用 yaml 解析 frontmatter，返回 `{name, description, type, time, timestamp}`
- `list_memory_files(type=None) → list[Path]` — 列出文件
- `delete_memory_file(path)` — 删文件 + 从 MEMORY.md 移除行
- `update_memory_index(type, entry)` — 追加/移除索引行

删除的方法：
- `select_relevant_memories` — 被 MemoryRetriever 替代
- `load_memories` — 由调用方自行注入

实现要点：
- `write_memory_file` 的 name 来自 LLM 提取的 `name` 字段（slug），生成 frontmatter 时自动写入当前日期（time）和 timestamp
- `read_memory_frontmatter` 使用 yaml 解析 `---` 之间的 frontmatter
- `delete_memory_file` 删除 .md 后调用 `update_memory_index` 移除 MEMORY.md 中对应行
- MEMORY.md 格式保持四类分区（`## user`, `## feedback`, `## project`, `## reference`）

- [ ] **Step 2: 验证文件读写**

Run:
```bash
python -c "
from memory.store import write_memory_file, read_memory_file, read_memory_frontmatter, read_memory_index, list_memory_files, delete_memory_file
path = write_memory_file('test_type', 'test_slug', '测试摘要', '这是一条测试记忆。')
print('写:', path)
content = read_memory_file(path)
print('读全文:', content[:50])
fm = read_memory_frontmatter(path)
print('frontmatter:', fm)
files = list_memory_files('test_type')
print('文件列表:', files)
delete_memory_file(path)
print('OK')
"
```

- [ ] **Step 3: Commit**

```bash
git add memory/store.py
git commit -m "refactor: simplify store.py to file I/O only, remove LLM retrieval"
```

---

## Task 8: memory/prompts.py — 提示词

**Files:**
- Create: `memory/prompts.py`

- [ ] **Step 1: 创建提取和蒸馏提示词**

```python
"""记忆系统提示词 — 提取和蒸馏两个阶段的 prompt 模板。"""

# ============================================================
# 提取提示词
# ============================================================

EXTRACTION_SYSTEM_PROMPT = """你是记忆管理员，任务是从即将丢弃的对话中提取值得长期记住的信息。

只提取三个月后仍有价值的信息。按「事件」维度归纳发生的事，不要按对话轮次逐条记录：
- 合并同一件事的多轮对话
- 只记录有意义的事件
- 保留关键的决策、结论和待办事项
- 闲聊、问候、过渡性对话不提取

## 四类记忆定义

type: user — 用户偏好、习惯、工作风格、技术水平
  例："我不喜欢用 class，用 dataclass 就行"
  例："我对 React 不熟，解释的时候多给示例"

type: feedback — 用户对 agent 行为的纠正或确认（双向）
  纠正例："不要用 var，用 const/let"
  确认例："对，以后就这样做"（记录被确认了什么行为）

type: project — 项目事实、技术栈、架构决策、截止日期
  例："这个项目用的 FastAPI + SQLAlchemy"
  例："截止日期 7月15号"

type: reference — 外部系统指针（文件路径、链接、工具名）
  例："Pinecone 控制台在 console.pinecone.io"
  只存指针，不存内容

## 反面示例 — 以下类型直接忽略

- 纯操作请求："帮我跑一下命令"、"读一下这个文件"
- 临时的文件查找："auth.py 在哪里"
- 单次交互纠正："哦不对，改回去"（没有模式的单次修正是噪音）
- 闲聊/问候："今天天气不错"、"吃饭了吗"
- 无结论的报错："这个报错了" → 如果没有给出解决办法，不提取
- 重复确认：和已有记忆内容完全一致的确认

## 输出格式

严格 JSON 数组，无 markdown 包裹，直接输出 JSON：

[{"type": "...", "name": "文件名slug", "description": "一行摘要", "body": "完整内容 markdown", "why": "为什么值得记"}]

字段说明：
- type: user / feedback / project / reference
- name: 文件名 slug，如 user_dataclass_prefer
- description: 一行摘要，供索引文件用
- body: 完整内容，markdown 格式
- why: 为什么值得长期记住（实质性理由，不存盘，仅用于约束你谨慎筛选）

why 字段要求：必须是实质内容。bad: "用户提过"（废话）good: "用户明确声明偏好，影响后续所有代码生成的技术选型"

对于每条候选记忆问自己：三个月后别人看这条，还有用吗？如果否，不提取。
无事可提取时返回 []。严禁编造对话中不存在的信息。"""

EXTRACTION_USER_TEMPLATE = """现有记忆列表（供去重参考，不要提取已存在的内容）：

{existing_memories}

即将丢弃的对话内容：

{messages}

请按上述格式输出 JSON 数组。"""

# ============================================================
# 蒸馏提示词
# ============================================================

DISTILLATION_SYSTEM_PROMPT = """你是记忆整理师，将散落的记忆文件提炼为精简的核心记忆。

在现有记忆基础上整理，输出完整更新内容：

- 合并提炼：含义相近的多条合并为一条高密度表述，而非简单罗列
- 新增萃取：从记忆文件中提取值得永久保留的新信息（偏好、决策、人物、规则、经验）
- 冲突更新：当新信息与旧条目矛盾时，以新信息为准，替换旧条目
- 清理无效：删除临时性记录、空白条目、格式残留、无意义、重复内容
- 删除冗余：已被更精炼表述涵盖的旧条目应删除，避免信息重复
- 上限 50 条，每条一句话概括
- 用 "- " 开头，不带日期前缀
- 严禁编造：只能基于提供的材料整理，不得添加材料中不存在的信息

输出格式：

[MEMORY]
- 条目一
- 条目二
...

[DREAM]
本次整理的发现：
- 发现了哪些重复或矛盾
- 从记忆文件中提取了什么新洞察
- 做了哪些清理和优化"""

DISTILLATION_USER_TEMPLATE = """当前 core.md 核心记忆：

{core_content}

近期记忆文件：

{memory_files}

请整理并输出更新后的核心记忆。"""
```

- [ ] **Step 2: Commit**

```bash
git add memory/prompts.py
git commit -m "feat: add memory extraction and distillation prompts"
```

---

## Task 9: memory/scorer.py — Score 公式

**Files:**
- Create: `memory/scorer.py`

- [ ] **Step 1: 创建 MemoryScorer 和 MemoryCandidate**

```python
"""记忆评分模块 — Relevance + Recency + Importance 公式。"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, date
from typing import Optional

from memory.config import MemoryConfig


@dataclass
class MemoryCandidate:
    """检索候选条目，携带向量检索结果 + 文件元数据。"""
    id: str                         # 向量库 id
    file_path: str                  # .md 文件相对路径，如 "user/user_1.md"
    body: str                       # 记忆正文内容
    type: MemoryType                # user / feedback / project / reference
    name: str                       # frontmatter name
    description: str                # frontmatter description
    time: str                       # frontmatter time，如 "2026年7月1号"
    timestamp: float                # frontmatter timestamp (epoch)
    is_evergreen: bool = False      # 是否蒸馏常青条目
    cosine_similarity: float = 0.0  # 向量余弦相似度
    relevance_score: float = 0.0
    recency_score: float = 0.0
    importance_score: float = 1.0
    final_score: float = 0.0


class MemoryScorer:
    """计算记忆候选的综合分数。

    Score = w1 × Relevance + w2 × Recency + w3 × Importance
    """

    def __init__(self, config: MemoryConfig | None = None):
        self.config = config or MemoryConfig()

    def score_one(
        self, candidate: MemoryCandidate, query_embedding: list[float] | None = None
    ) -> float:
        """计算单条候选的最终分数。"""
        relevance = candidate.cosine_similarity  # 已在 retriever 中设置
        recency = self._calc_recency(candidate)
        importance = self._calc_importance(candidate)

        candidate.relevance_score = relevance
        candidate.recency_score = recency
        candidate.importance_score = importance
        candidate.final_score = (
            self.config.relevance_weight * relevance
            + self.config.recency_weight * recency
            + self.config.importance_weight * importance
        )
        return candidate.final_score

    def _calc_recency(self, candidate: MemoryCandidate) -> float:
        """指数衰减：exp(-ln(2) / half_life * age_days)。常青条目 = 1.0。"""
        if candidate.is_evergreen:
            return 1.0
        try:
            age_days = (datetime.now().timestamp() - candidate.timestamp) / 86400.0
        except Exception:
            age_days = 0.0
        if age_days < 0:
            age_days = 0.0
        half_life = self.config.recency_half_life_days
        return math.exp(-math.log(2) / half_life * age_days)

    def _calc_importance(self, candidate: MemoryCandidate) -> float:
        """常青条目 × 1.5，普通条目 × 1.0。"""
        if candidate.is_evergreen:
            return self.config.evergreen_importance_boost
        return 1.0

    def score_all(
        self, candidates: list[MemoryCandidate],
        query_embedding: list[float] | None = None,
    ) -> list[MemoryCandidate]:
        """批量评分并排序（降序）。"""
        for c in candidates:
            self.score_one(c, query_embedding)
        candidates.sort(key=lambda c: c.final_score, reverse=True)
        return candidates
```

- [ ] **Step 2: 验证评分逻辑**

Run:
```bash
python -c "
from memory.scorer import MemoryScorer, MemoryCandidate
from memory.config import MemoryConfig
import time

c = MemoryCandidate(
    id='1', file_path='user/u1.md', body='测试', type='user',
    name='test', description='测试', time='2026年7月1号',
    timestamp=time.time() - 86400 * 3,  # 3 天前
    cosine_similarity=0.85,
)
s = MemoryScorer()
score = s.score_one(c)
print(f'Relevance={c.relevance_score:.3f} Recency={c.recency_score:.3f} Importance={c.importance_score:.3f} Final={c.final_score:.3f}')

# 常青条目
c2 = MemoryCandidate(
    id='2', file_path='user/u2.md', body='常青', type='user',
    name='evergreen', description='常青', time='2026年7月1号',
    timestamp=time.time() - 86400 * 30,  # 30 天前
    is_evergreen=True, cosine_similarity=0.80,
)
s.score_all([c, c2])
print(f'普通: {c.final_score:.3f}, 常青: {c2.final_score:.3f}')
print('OK')
"
```

- [ ] **Step 3: Commit**

```bash
git add memory/scorer.py
git commit -m "feat: add MemoryScorer with relevance/recency/importance formula"
```

---

## Task 10: memory/writer.py — 写记忆

**Files:**
- Create: `memory/writer.py`

- [ ] **Step 1: 创建 MemoryWriter**

```python
"""记忆写入管 — 过滤 → 去重 → 写文件 → embed → 向量库。"""

from __future__ import annotations

import hashlib
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime

from vector_store.base import VectorCollection, Metadata
from model.embedders import BaseEmbedder

from memory.store import (
    write_memory_file, update_memory_index, read_memory_index,
)
from memory.config import MemoryConfig, MemoryType


@dataclass
class ExtractedItem:
    """LLM 提取的单条记忆原始数据。"""
    type: MemoryType     # 枚举，非原始字符串
    name: str            # slug
    description: str
    body: str
    why: str = ""        # 代码丢弃，不存盘


@dataclass
class WriteResult:
    """一次写入操作的结果摘要。"""
    written: int = 0
    skipped_duplicate: int = 0
    skipped_sentinel: int = 0
    ids: list[str] = field(default_factory=list)
    file_paths: list[str] = field(default_factory=list)


class MemoryWriter:
    """将 LLM 提取结果写入 .md 文件 + 向量库的管道。

    流程：丢 why → 哨兵过滤 → MD5去重 → slug 冲突检查
         → 写 .md → embed → 向量库 add → 更新索引

    写操作全程持写锁，确保写入期间无并发读写。
    """

    SENTINEL_VALUES = {"无", "None", "[]", "", " ", "null", "NULL", "空"}

    def __init__(
        self,
        collections: dict[str, VectorCollection],
        embedder: BaseEmbedder,
        rwlock: RWLock,                            # 外部注入，全局共享
        config: MemoryConfig | None = None,
    ):
        self.collections = collections
        self.embedder = embedder
        self.rwlock = rwlock
        self.config = config or MemoryConfig()
        self._id_counter: int = 0
        self._id_lock = threading.Lock()           # 保护 _id_counter
        self._cache_lock = threading.Lock()         # 保护 _md5_cache
        self._md5_cache: dict[str, set[str]] = {}   # type.value -> {hash,}

    def _next_id(self) -> str:
        with self._id_lock:
            self._id_counter += 1
            return str(self._id_counter)

    def _is_sentinel(self, item: ExtractedItem) -> bool:
        if not item.body or not item.body.strip():
            return True
        if item.body.strip() in self.SENTINEL_VALUES:
            return True
        return False

    def _is_duplicate(self, item: ExtractedItem) -> bool:
        content_hash = hashlib.md5(item.body.encode()).hexdigest()[:12]
        type_key = item.type.value
        with self._cache_lock:
            cache = self._md5_cache.setdefault(type_key, set())
            if content_hash in cache:
                return True
            if len(cache) >= self.config.per_category_md5_cache_size:
                cache.clear()
            cache.add(content_hash)
        return False

    def _resolve_slug(self, item: ExtractedItem) -> str:
        """检查同 slug 冲突，追加 _2, _3。"""
        from memory.store import list_memory_files
        existing = list_memory_files(item.type.value)
        existing_names = {p.stem for p in existing}
        slug = f"{item.type.value}_{item.name}"
        if slug not in existing_names:
            return slug
        n = 2
        while f"{slug}_{n}" in existing_names:
            n += 1
        return f"{slug}_{n}"

    def write(self, items: list[ExtractedItem]) -> WriteResult:
        with self.rwlock.write_lock(timeout=30.0):
            return self._write_unsafe(items)

    def _write_unsafe(self, items: list[ExtractedItem]) -> WriteResult:
        result = WriteResult()

        for item in items:
            type_str = item.type.value

            # 1. 哨兵过滤
            if self._is_sentinel(item):
                result.skipped_sentinel += 1
                continue

            # 2. MD5 去重
            if self._is_duplicate(item):
                result.skipped_duplicate += 1
                continue

            # 3. slug 冲突 → 追加序号
            slug = self._resolve_slug(item)

            # 4. 写 .md 文件
            now = datetime.now()
            time_str = f"{now.year}年{now.month}月{now.day}号"
            timestamp = time.time()
            file_path = write_memory_file(
                type_str, slug, item.description, item.body,
                time_str=time_str, timestamp=timestamp,
            )

            # 5. 生成 embedding
            embedding = self.embedder.encode_single(item.body)

            # 6. 写入向量库（id 线程安全）
            vid = self._next_id()
            metadata: Metadata = {
                "name": item.name,
                "description": item.description,
                "type": type_str,
                "time": time_str,
                "timestamp": timestamp,
                "file_path": file_path,
            }
            if type_str in self.collections:
                self.collections[type_str].add(
                    ids=[vid], embeddings=[embedding],
                    documents=[item.body], metadatas=[metadata],
                )

            # 7. 更新 MEMORY.md
            update_memory_index(type_str, {
                "file": file_path,
                "description": item.description,
            })

            result.written += 1
            result.ids.append(vid)
            result.file_paths.append(file_path)

        return result
```

- [ ] **Step 2: 验证基本写入流程（用 JSONVectorStore）**

Run:
```bash
python -c "
from vector_store.json_store import JSONVectorStore
from model.embedders import RemoteEmbedder
from memory.writer import MemoryWriter, ExtractedItem

# 用轻量 JSON store 测试
store = JSONVectorStore('.test_memory_writer')
col = store.get_or_create_collection('user')

# 需要 mock embedder — 如果没有真正的 embedder，先用一个简单 stub
class StubEmbedder:
    def encode_single(self, text):
        return [0.1] * 8

writer = MemoryWriter(collections={'user': col}, embedder=StubEmbedder())
items = [ExtractedItem(type=MemoryType.USER, name='test', description='测试', body='这是一条测试记忆')]
result = writer.write(items)
print(f'写入: {result.written}, 跳过重复: {result.skipped_duplicate}')
print('OK')
"
```

- [ ] **Step 3: Commit**

```bash
git add memory/writer.py
git commit -m "feat: add MemoryWriter with sentinel filter, MD5 dedup, and embed pipeline"
```

---

## Task 11: memory/retriever.py — 分槽并行检索

**Files:**
- Create: `memory/retriever.py`

- [ ] **Step 1: 创建 MemoryRetriever**

```python
"""记忆分槽并行检索 — 四类独立召回 + 汇总评分 + 冲突抑制。"""

from __future__ import annotations

from typing import Optional

from vector_store.base import VectorCollection
from model.embedders import BaseEmbedder
from memory.scorer import MemoryScorer, MemoryCandidate
from memory.store import read_memory_frontmatter, read_memory_file
from memory.config import MemoryConfig


class MemoryRetriever:
    """分槽并行检索：四类各取 top-k，汇总 score_all()，返回 Top-N。

    检索操作持读锁，多读者可并行。
    """

    def __init__(
        self,
        collections: dict[str, VectorCollection],
        embedder: BaseEmbedder,
        rwlock: RWLock,
        scorer: MemoryScorer | None = None,
        config: MemoryConfig | None = None,
    ):
        self.collections = collections
        self.embedder = embedder
        self.rwlock = rwlock
        self.scorer = scorer or MemoryScorer(config)
        self.config = config or MemoryConfig

    def retrieve(
        self, query: str,
        top_k_per_category: int | None = None,
        final_n: int | None = None,
    ) -> list[MemoryCandidate]:
        with self.rwlock.read_lock(timeout=10.0):
            return self._retrieve_unsafe(query, top_k_per_category, final_n)

    def _retrieve_unsafe(
        self, query: str,
        top_k_per_category: int | None,
        final_n: int | None,
    ) -> list[MemoryCandidate]:
        top_k = top_k_per_category or self.config.top_k_per_category
        final_n = final_n or self.config.final_top_n

        query_emb = self.embedder.encode_single(query)

        # 1. 四类并行召回（顺序 for 实现，后续可改 concurrent）
        all_candidates: list[MemoryCandidate] = []
        for mem_type, collection in self.collections.items():
            result = collection.query(query_emb, n_results=top_k)
            for i, vid in enumerate(result.ids):
                meta = result.metadatas[i] if result.metadatas else {}
                dist = result.distances[i] if result.distances else 1.0

                file_path = meta.get("file_path", "")
                # 读取 frontmatter
                fm = {}
                try:
                    fm = read_memory_frontmatter(file_path)
                except Exception:
                    pass

                candidate = MemoryCandidate(
                    id=vid,
                    file_path=file_path,
                    body=result.documents[i] if result.documents else "",
                    type=mem_type,
                    name=fm.get("name", meta.get("name", "")),
                    description=fm.get("description", meta.get("description", "")),
                    time=fm.get("time", meta.get("time", "")),
                    timestamp=fm.get("timestamp", meta.get("timestamp", 0.0)),
                    is_evergreen=self._check_evergreen(file_path),
                    cosine_similarity=1.0 - dist,  # distance → similarity
                )
                all_candidates.append(candidate)

        # 2. 汇总评分
        self.scorer.score_all(all_candidates, query_emb)

        # 3. 同类别内冲突抑制
        self._suppress_conflicts(all_candidates)

        # 4. 重新排序 + 截取
        all_candidates.sort(key=lambda c: c.final_score, reverse=True)
        return all_candidates[:final_n]

    def _suppress_conflicts(self, candidates: list[MemoryCandidate]):
        """在同一类别内，对相似度 > threshold 的 pair 做 boost/suppress。"""
        threshold = self.config.conflict_similarity_threshold
        boost = self.config.boost_factor
        suppress = self.config.suppress_factor

        # 按类别分组
        by_type: dict[str, list[MemoryCandidate]] = {}
        for c in candidates:
            by_type.setdefault(c.type, []).append(c)

        for mem_type, group in by_type.items():
            for i in range(len(group)):
                for j in range(i + 1, len(group)):
                    if group[i].cosine_similarity > threshold and \
                       group[j].cosine_similarity > threshold:
                        if group[i].timestamp > group[j].timestamp:
                            group[i].final_score *= boost
                            group[j].final_score *= suppress
                        else:
                            group[j].final_score *= boost
                            group[i].final_score *= suppress

    def _check_evergreen(self, file_path: str) -> bool:
        """检查是否蒸馏常青条目：读取 core.md 判断。"""
        # 简化实现：如果文件路径包含 "core" 或来自 core.md
        return "core" in file_path.lower()
```

- [ ] **Step 2: Commit**

```bash
git add memory/retriever.py
git commit -m "feat: add MemoryRetriever with parallel category search and conflict suppression"
```

---

## Task 12: memory/lifecycle.py — 双轨淘汰

**Files:**
- Create: `memory/lifecycle.py`

- [ ] **Step 1: 创建 MemoryLifecycle**

```python
"""记忆生命周期管理 — 容量上限 + 过期淘汰双轨机制。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from vector_store.base import VectorCollection
from memory.store import list_memory_files, delete_memory_file, read_memory_frontmatter
from memory.config import MemoryConfig


@dataclass
class EvictResult:
    """淘汰结果摘要。"""
    evicted_capacity: int = 0  # 容量淘汰数
    evicted_expired: int = 0   # 过期淘汰数
    details: list[str] = None  # 淘汰详情

    def __post_init__(self):
        self.details = []


class MemoryLifecycle:
    """双轨淘汰：各类别独立计数、独立淘汰。

    轨道一：每类文件数 > per_category_cap → LRU 删除最老 N 条
    轨道二：age > max_age_days → 直接删除
    蒸馏到 core.md 的常青条目不受轨道二影响

    淘汰操作持写锁，确保删除期间无并发读写。
    """

    def __init__(
        self,
        collections: dict[str, VectorCollection],
        rwlock: RWLock,
        config: MemoryConfig | None = None,
    ):
        self.collections = collections
        self.rwlock = rwlock
        self.config = config or MemoryConfig()

    def check_and_evict(self) -> EvictResult:
        with self.rwlock.write_lock(timeout=30.0):
            return self._evict_unsafe()

    def _evict_unsafe(self) -> EvictResult:
        result = EvictResult()
        now = datetime.now()

        for mem_type, collection in self.collections.items():
            # 获取该类别全部向量条目（带 metadata）
            all_entries = collection.get()
            if not all_entries.ids:
                continue

            # 按 timestamp 排序
            entries = []
            for i, eid in enumerate(all_entries.ids):
                meta = all_entries.metadatas[i] if all_entries.metadatas else {}
                ts = meta.get("timestamp", 0.0)
                entries.append((eid, ts, meta))

            entries.sort(key=lambda x: x[1])  # 最老的在前

            # 轨道二：过期淘汰
            expired_ids = []
            for eid, ts, meta in entries:
                age_days = (now.timestamp() - ts) / 86400.0 if ts else 0
                if age_days > self.config.max_age_days:
                    expired_ids.append(eid)

            if expired_ids:
                collection.delete(expired_ids)
                for eid in expired_ids:
                    fp = self._find_file_path(entries, eid)
                    if fp:
                        delete_memory_file(fp)
                result.evicted_expired += len(expired_ids)

            # 轨道一：容量淘汰（重新获取有效条目）
            remaining = collection.count()
            if remaining > self.config.per_category_cap:
                excess = remaining - self.config.per_category_cap
                to_evict = max(excess, self.config.eviction_lru_batch)
                still_entries = [
                    (eid, ts, meta) for eid, ts, meta in entries
                    if eid not in expired_ids
                ]
                for eid, ts, meta in still_entries[:to_evict]:
                    collection.delete([eid])
                    fp = meta.get("file_path", "")
                    if fp:
                        delete_memory_file(fp)
                result.evicted_capacity += min(to_evict, len(still_entries))

        return result

    def _find_file_path(self, entries: list[tuple], eid: str) -> str:
        for entry_id, _, meta in entries:
            if entry_id == eid:
                return meta.get("file_path", "")
        return ""
```

- [ ] **Step 2: Commit**

```bash
git add memory/lifecycle.py
git commit -m "feat: add MemoryLifecycle with dual-track eviction"
```

---

## Task 13: memory/distiller.py — 蒸馏

**Files:**
- Create: `memory/distiller.py`

- [ ] **Step 1: 创建 MemoryDistiller**

```python
"""记忆蒸馏模块 — 跨四类提炼核心记忆。

蒸馏是唯一跨越四类边界操作，将四类记忆文件的精华提炼进 core.md。
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from memory.config import MemoryConfig
from memory.store import list_memory_files, read_memory_file
from memory.prompts import DISTILLATION_SYSTEM_PROMPT, DISTILLATION_USER_TEMPLATE


@dataclass
class DistillResult:
    """蒸馏结果。"""
    core_content: str = ""   # [MEMORY] 部分
    dream_content: str = ""  # [DREAM] 部分
    success: bool = False


class MemoryDistiller:
    """蒸馏 — 唯一跨四类操作。异步执行，不阻塞对话。

    锁策略（防死锁关键）：
    1. 读锁 → 读取所有 .md 文件（与检索并行安全）
    2. 释放读锁 → LLM 调用（耗时操作不持锁）
    3. 写锁 → 覆写 core.md + dreams（与写入互斥）
    """

    def __init__(self, rwlock: RWLock, config: MemoryConfig | None = None):
        self.rwlock = rwlock
        self.config = config or MemoryConfig()
        self._llm_call = None  # 由外部注入

    def set_llm(self, llm_callable):
        """注入 LLM 调用函数。llm_callable(prompt: str) -> str"""
        self._llm_call = llm_callable

    def should_distill(self) -> bool:
        """任一类文件数 >= threshold 时返回 True。读锁检查，轻量操作。"""
        for mem_type in ["user", "feedback", "project", "reference"]:
            files = list_memory_files(mem_type)
            if len(files) >= self.config.distill_threshold:
                return True
        return False

    def distill(self) -> DistillResult:
        """执行蒸馏（同步调用，由外部包裹异步线程）。"""
        if not self._llm_call:
            return DistillResult(success=False)

        # 阶段 1: 读锁 → 读取所有记忆文件（快照）
        with self.rwlock.read_lock(timeout=10.0):
            memory_files_content = []
            for mem_type in ["user", "feedback", "project", "reference"]:
            for fp in list_memory_files(mem_type):
                try:
                    content = read_memory_file(str(fp))
                    memory_files_content.append(f"## {fp}\n\n{content}")
                except Exception:
                    pass

        # 阶段 1（末尾 — 读锁内）：读取现有 core.md
        core_path = Path(self.config.memory_dir) / "core.md"
        core_content = ""
        if core_path.exists():
            core_content = core_path.read_text(encoding="utf-8")

        # 读锁在此释放 — 后续 LLM 调用不持锁

        # 阶段 2: 无锁 → LLM 调用（耗时操作）
        prompt = DISTILLATION_USER_TEMPLATE.format(
            core_content=core_content or "(无)",
            memory_files="\n\n---\n\n".join(memory_files_content),
        )
        try:
            response = self._llm_call(
                DISTILLATION_SYSTEM_PROMPT + "\n\n" + prompt
            )
        except Exception:
            return DistillResult(success=False)

        # 解析输出
        mem_match = re.search(r'\[MEMORY\]\s*\n(.*?)(?=\[DREAM\]|\Z)', response, re.DOTALL)
        dream_match = re.search(r'\[DREAM\]\s*\n(.*?)\Z', response, re.DOTALL)
        memory_content = mem_match.group(1).strip() if mem_match else ""
        dream_content = dream_match.group(1).strip() if dream_match else ""

        # 阶段 3: 写锁 → 覆写文件（与写入器互斥）
        with self.rwlock.write_lock(timeout=30.0):
            if memory_content:
                core_path.write_text(memory_content, encoding="utf-8")
            if dream_content:
                dreams_dir = Path(self.config.memory_dir) / "dreams"
                dreams_dir.mkdir(parents=True, exist_ok=True)
                today = datetime.now().strftime("%Y-%m-%d")
                (dreams_dir / f"{today}.md").write_text(dream_content, encoding="utf-8")

        return DistillResult(
            core_content=memory_content,
            dream_content=dream_content,
            success=True,
        )

    def distill_async(self) -> threading.Thread:
        """异步蒸馏，不阻塞调用方。"""
        t = threading.Thread(target=self.distill, daemon=True)
        t.start()
        return t
```

- [ ] **Step 2: Commit**

```bash
git add memory/distiller.py
git commit -m "feat: add MemoryDistiller for cross-category core memory consolidation"
```

---

## Task 14: skills/ — 注入 VectorCollection

**Files:**
- Modify: `skills/skill_indexer.py`
- Modify: `skills/skill_retriever.py`

- [ ] **Step 1: 改造 SkillIndexer — 去掉 chromadb import，注入 VectorCollection**

修改 `skills/skill_indexer.py` 的 `__init__`：

```python
# 旧代码（删除）：
# import chromadb
# from chromadb.config import Settings
# self.client = chromadb.PersistentClient(path=persist_dir, settings=Settings(...))
# self.collection = self.client.get_or_create_collection(...)

# 新代码：
from vector_store.base import VectorCollection

class SkillIndexer:
    COLLECTION_NAME = "skills"

    def __init__(self, encoder: SkillEncoder,
                 collection: VectorCollection):
        self.encoder = encoder
        self.collection = collection  # 注入，不再自己创建

    # build_index 中：
    # existing = self.collection.get()
    # self.collection.delete(ids=existing["ids"])  # 如果 existing["ids"] 非空
    # self.collection.add(ids=ids, embeddings=embeddings, metadatas=metadatas, documents=documents)

    # sync 中：
    # existing = self.collection.get()
    # db_ids = set(existing.ids)  # 改为 .ids

    # add_skill 中：
    # self.collection.add(ids=[skill_id], embeddings=[emb], metadatas=[{...}], documents=[text])

    # deactivate_skill 中：
    # self.collection.update(ids=[skill_id], metadatas=[{"active": False}])

    # remove_skill 中：
    # self.collection.delete(ids=[skill_id])

    # get_ids 中：
    # result = self.collection.get(); return result.ids

    # count_active 中：
    # result = self.collection.get(where={"active": True}); return len(result.ids)
```

- [ ] **Step 2: 改造 SkillRetriever — 注入 VectorCollection**

修改 `skills/skill_retriever.py`：

```python
# 旧：self.collection = indexer.collection
# 新：
from vector_store.base import VectorCollection

class SkillRetriever:
    def __init__(self, encoder: SkillEncoder, collection: VectorCollection):
        self.encoder = encoder
        self.collection = collection  # 直接注入

    # retrieve 中：
    # results = self.collection.query(query_embedding=q_emb, n_results=top_k, where={"active": True})
    # ids = results.ids  # 改为 .ids
    # distances = results.distances  # 改为 .distances
    # metadatas = results.metadatas  # 改为 .metadatas
```

- [ ] **Step 3: 验证 skills 模块可导入**

Run: `python -c "from skills.skill_indexer import SkillIndexer; from skills.skill_retriever import SkillRetriever; print('OK')"`

- [ ] **Step 4: Commit**

```bash
git add skills/skill_indexer.py skills/skill_retriever.py
git commit -m "refactor: inject VectorCollection into SkillIndexer and SkillRetriever"
```

---

## Task 15: memory/__init__.py — 导出新 API

**Files:**
- Modify: `memory/__init__.py`

- [ ] **Step 1: 更新导出**

```python
"""长期记忆模块 — 四类隔离的向量记忆系统。"""

from memory.config import MemoryConfig
from memory.store import (
    write_memory_file, read_memory_index, read_memory_file,
    read_memory_frontmatter, list_memory_files, delete_memory_file,
    update_memory_index,
)
from memory.writer import MemoryWriter, ExtractedItem, WriteResult
from memory.retriever import MemoryRetriever
from memory.scorer import MemoryScorer, MemoryCandidate
from memory.lifecycle import MemoryLifecycle, EvictResult
from memory.distiller import MemoryDistiller, DistillResult

__all__ = [
    # Config
    "MemoryConfig",
    # Store
    "write_memory_file", "read_memory_index", "read_memory_file",
    "read_memory_frontmatter", "list_memory_files", "delete_memory_file",
    "update_memory_index",
    # Writer
    "MemoryWriter", "ExtractedItem", "WriteResult",
    # Retriever
    "MemoryRetriever",
    # Scorer
    "MemoryScorer", "MemoryCandidate",
    # Lifecycle
    "MemoryLifecycle", "EvictResult",
    # Distiller
    "MemoryDistiller", "DistillResult",
]
```

不再导出：`ContextCompressor`, `tool_result_budget`, `write_transcript`, `estimate_size`, `summarize`, `build_compact_instruction`（这些已由 `compact/` 导出）。

- [ ] **Step 2: 验证导入**

Run: `python -c "from memory import MemoryWriter, MemoryRetriever, MemoryLifecycle, MemoryDistiller, MemoryConfig; print('OK')"`

- [ ] **Step 3: Commit**

```bash
git add memory/__init__.py
git commit -m "refactor: update memory __init__.py to export new vector memory API"
```

---

## Task 16: main.py + SkillRouter — 整合集成

**Files:**
- Modify: `main.py`
- Modify: `skills/skill_router.py` (if SkillRouter.startup 需要改)

- [ ] **Step 1: 更新 main.py 的 import**

```python
# 旧
from memory import ContextCompressor, extract_memories, consolidate_memories
# 新
from compact import ContextCompressor
from memory import (
    MemoryWriter, MemoryRetriever, MemoryLifecycle, MemoryDistiller,
    MemoryConfig, MemoryScorer,
    extract_memories, consolidate_memories,  # 临时保留兼容
)
from vector_store.chroma_store import ChromaVectorStore
```

- [ ] **Step 2: 在 main.py 启动时初始化记忆系统**

在文件顶部或 `_init_skill_router()` 之后添加 `_init_memory_system()`：

```python
_memory_system_initialized = False
memory_writer: MemoryWriter = None
memory_retriever: MemoryRetriever = None
memory_lifecycle: MemoryLifecycle = None
memory_distiller: MemoryDistiller = None


def _init_memory_system():
    global _memory_system_initialized, memory_writer, memory_retriever
    global memory_lifecycle, memory_distiller
    if _memory_system_initialized:
        return

    config = MemoryConfig()
    vector_store = ChromaVectorStore(persist_dir=str(MEMORY_DIR / ".chroma"))

    # 四类 collection
    collections = {}
    for mem_type in ["user", "feedback", "project", "reference"]:
        collections[mem_type] = vector_store.get_or_create_collection(
            f"memory_{mem_type}",
        )

    # 复用 embedder（从 skill router 的 embedder 获取，或新建）
    from model.embedders import RemoteEmbedder
    from config import EMBED_API_URL, EMBED_API_KEY, EMBED_MODEL_NAME, EMBED_API_FORMAT
    memory_embedder = RemoteEmbedder(
        EMBED_API_URL, EMBED_API_KEY, EMBED_MODEL_NAME,
        api_format=EMBED_API_FORMAT,
    )

    scorer = MemoryScorer(config)
    memory_writer = MemoryWriter(collections, memory_embedder, config)
    memory_retriever = MemoryRetriever(collections, memory_embedder, scorer, config)
    memory_distiller = MemoryDistiller(config)
    memory_distiller.set_llm(lambda p: _call_llm(p))
    memory_lifecycle = MemoryLifecycle(collections, config)

    _memory_system_initialized = True


def _call_llm(prompt: str) -> str:
    """调用 agent LLM 用于蒸馏。"""
    from config import client, MODEL
    resp = client.messages.create(
        model=MODEL, max_tokens=4096,
        messages=[{"role": "user", "content": prompt}],
    )
    return resp.content[0].text
```

- [ ] **Step 3: 在 agent_loop 中集成记忆调用**

在 `agent_loop` 函数中：

```python
def agent_loop(messages: list, context: dict):
    _init_skill_router()
    _init_memory_system()

    while True:
        # ... 现有逻辑 ...

        # 检索相关记忆注入 system prompt
        if memory_retriever and messages:
            last_user = next((m["content"] for m in reversed(messages)
                              if m["role"] == "user"), "")
            if isinstance(last_user, str) and last_user.strip():
                memories = memory_retriever.retrieve(last_user)
                if memories:
                    memory_text = "\n".join(
                        f"[{m.type}] {m.body}" for m in memories
                    )
                    system = f"{system}\n\n<relevant_memories>\n{memory_text}\n</relevant_memories>"

        # ... API 调用 ...

        # L3 压缩前提取记忆（在 ContextCompressor.compress 内部触发）
        # 这里先做简单调用：
        if memory_writer:
            # extract_memories 应改由 compact pipeline 的 L3 前回调触发
            # 暂时保留原有 extract_memories 逻辑，后续逐步迁移
            pass

        # 淘汰检查
        if memory_lifecycle:
            memory_lifecycle.check_and_evict()

        # 蒸馏检查
        if memory_distiller and memory_distiller.should_distill():
            memory_distiller.distill_async()
```

- [ ] **Step 4: 修改 SkillRouter.startup() — 注入 VectorCollection**

```python
# skills/skill_router.py
from vector_store.chroma_store import ChromaVectorStore

def startup(self):
    ...
    vector_store = ChromaVectorStore(persist_dir=str(self.index_dir))
    skills_col = vector_store.get_or_create_collection("skills")

    self.indexer = SkillIndexer(encoder=encoder, collection=skills_col)
    self.retriever = SkillRetriever(encoder=encoder, collection=skills_col)
    ...
```

- [ ] **Step 5: 验证 main.py 可导入**

Run: `python -c "import main; print('OK')"`

- [ ] **Step 6: Commit**

```bash
git add main.py skills/skill_router.py
git commit -m "feat: integrate vector memory system into main agent loop"
```

---

## Task 17: 清理 + 测试验证

**Files:**
- Remove: `memory/pipeline.py`, `memory/micro_compact.py`, `memory/summary_compact.py` (already moved)
- 测试: `test/compact/test_compact.py`, `test/memory/test_memory.py`

- [ ] **Step 1: 确认迁移完成，删除旧文件**

```bash
# 确认 compact/ 下文件存在
ls compact/pipeline.py compact/micro_compact.py compact/summary_compact.py

# 确认 git mv 已完成（这些文件在 git 中应已移动到 compact/）
git status
```

如果 git mv 正确执行，memory/ 下不应再有这些文件（它们显示为 deleted）。

- [ ] **Step 2: 验证全链路导入无遗漏**

Run:
```bash
python -c "
from vector_store import VectorStore, VectorCollection, QueryResult
from vector_store.chroma_store import ChromaVectorStore
from vector_store.json_store import JSONVectorStore
from compact import ContextCompressor
from memory import (
    MemoryWriter, MemoryRetriever, MemoryScorer, MemoryLifecycle,
    MemoryDistiller, MemoryConfig,
    write_memory_file, read_memory_file, read_memory_frontmatter,
    read_memory_index, list_memory_files, delete_memory_file,
)
from skills.skill_indexer import SkillIndexer
from skills.skill_retriever import SkillRetriever
print('All imports OK')
"
```

- [ ] **Step 3: 验证现有测试未破坏**

Run: `python test/test_hooks.py`
Expected: 全部 PASS

- [ ] **Step 4: 验证 simulate_hooks.py 未破坏**

Run: `python test/simulate_hooks.py`
Expected: 正常运行

- [ ] **Step 5: Commit**

```bash
git add -u  # 包含删除的文件
git commit -m "chore: finalize module split, verify all imports"
```

---

## 并发安全审计

全局 `RWLock` 实例（`memory/lock.py`）由 `main.py` 创建，注入所有组件。以下汇总各操作并发策略：

| 操作 | 锁 | 说明 |
|------|-----|------|
| `Retriever.retrieve()` | 读锁 | 多读者并行，向量查询 + 文件读取安全 |
| `Writer.write()` | 写锁 | 排他，确保写入期间无并发读写 |
| `Lifecycle.check_and_evict()` | 写锁 | 排他，删除期间无并发读写 |
| `Distiller.distill()` | 读锁 → 无锁 → 写锁 | 读文件(读锁) → LLM(无锁，耗时不持锁) → 写 core.md(写锁) |
| `Distiller.should_distill()` | 无锁 | 轻量文件计数，瞬时完成 |

**锁内剩余的内部并发保护：**

| 内部锁 | 保护对象 | 原因 |
|--------|---------|------|
| `Writer._id_lock` | `_id_counter` | 写锁内串行，但保留内部锁作为防御编程 |
| `Writer._cache_lock` | `_md5_cache` | 同上，写锁内但 MD5 缓存操作独立保护 |

**防死锁设计：**

- 不存在嵌套加锁（所有操作只持一个 RWLock 锁）
- 蒸馏的 LLM 调用在锁外执行，是最关键的死锁预防措施
- 读者不升级写锁，写者不降级读锁
- 所有 `acquire_*` 带 timeout，防止无限等待
- 写优先：有写者排队时新读者阻塞，防写饥饿

**不处理的边界场景：**

| 场景 | 理由 |
|------|------|
| JSON store 文件级竞态 | 模式 A 单机单线程场景，不引入文件锁 |
| 蒸馏 snapshot 后文件被删 | try/except 跳过，不影响蒸馏质量 |
| Writer slug 冲突 | 概率极低，追加序号兜底，最多浪费一个 id |
