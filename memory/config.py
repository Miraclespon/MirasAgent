"""记忆系统配置 — 记忆相关的参数集中管理。"""

from pathlib import Path
from config import WORKDIR
from enum import Enum
from dataclasses import dataclass


class MemoryType(Enum):
    USER = "user"
    FEEDBACK = "feedback"
    PROJECT = "project"
    REFERENCE = "reference"

    def __str__(self) -> str:
        return self.value


@dataclass
class MemoryConfig:
    # 路径
    memory_dir: str = str(MEMORY_DIR) if 'MEMORY_DIR' in dir() else "~/.memory"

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


# ═══ 记忆存储路径 ═══
MEMORY_DIR = WORKDIR / ".memory"
MEMORY_DIR.mkdir(exist_ok=True)
MEMORY_INDEX = MEMORY_DIR / "MEMORY.md"
MEMORY_TYPES = [t.value for t in MemoryType]
CONSOLIDATE_THRESHOLD = 10            # 记忆文件数 ≥ 此值时触发合并
