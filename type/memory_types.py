"""记忆系统类型定义 — 枚举、数据类等纯类型，不包含逻辑。"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class MemoryType(Enum):
    USER = "user"
    FEEDBACK = "feedback"
    PROJECT = "project"
    REFERENCE = "reference"

    def __str__(self) -> str:
        return self.value


@dataclass
class MemoryCandidate:
    """检索候选条目，携带向量检索结果 + 文件元数据。"""
    id: str                         # 向量库 id
    file_path: str                  # .md 文件相对路径
    body: str                       # 记忆正文内容
    type: MemoryType                # user / feedback / project / reference
    name: str                       # frontmatter name
    description: str                # frontmatter description
    time: str                       # frontmatter time
    timestamp: float                # frontmatter timestamp (epoch)
    is_evergreen: bool = False      # 是否蒸馏常青条目
    cosine_similarity: float = 0.0  # 向量余弦相似度
    relevance_score: float = 0.0
    recency_score: float = 0.0
    importance_score: float = 1.0
    final_score: float = 0.0


@dataclass
class ExtractedItem:
    """LLM 提取的单条记忆原始数据。"""
    type: MemoryType
    name: str
    description: str
    body: str
    why: str = ""


@dataclass
class WriteResult:
    """一次写入操作的结果摘要。"""
    written: int = 0
    skipped_duplicate: int = 0
    skipped_sentinel: int = 0
    ids: list[str] = field(default_factory=list)
    file_paths: list[str] = field(default_factory=list)


@dataclass
class EvictResult:
    """淘汰结果摘要。"""
    evicted_capacity: int = 0
    evicted_expired: int = 0
    details: list[str] = field(default_factory=list)


@dataclass
class DistillResult:
    """蒸馏结果。"""
    core_content: str = ""
    dream_content: str = ""
    success: bool = False
