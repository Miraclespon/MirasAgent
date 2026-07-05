"""记忆系统配置 — 记忆相关的参数集中管理。"""

from pathlib import Path
from config import WORKDIR
from dataclasses import dataclass

from type.memory_types import MemoryType

# ---- 路径常量 ----
MEMORY_DIR = WORKDIR / ".memory"
MEMORY_INDEX = MEMORY_DIR / "MEMORY.md"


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

    # === CoT 提取 ===
    use_cot_extraction: bool = True
    cot_steps: tuple[str, ...] = (
        "事件概括：合并多轮对话中的同一件事，不要逐轮复述",
        "分类匹配：对照四类记忆定义（user/feedback/project/reference），判断归属",
        "价值判断：「三个月后这条信息对后续对话还有指导价值吗？」——纯操作请求、闲聊、临时查找、无结论报错 → 不提取",
        "依据检查：推导出的内容是否在对话中有明确依据？（防止编造和推测）",
    )

    # === Evaluator 校验 ===
    use_evaluator: bool = True
    evaluator_model: str = ""

    # === 向量去重 ===
    use_vector_dedup: bool = True
    vector_dedup_similarity_threshold: float = 0.85
    vector_dedup_top_k: int = 3


# ═══ 记忆存储路径 ═══
MEMORY_DIR = WORKDIR / ".memory"
MEMORY_DIR.mkdir(exist_ok=True)
MEMORY_INDEX = MEMORY_DIR / "MEMORY.md"
MEMORY_TYPES = [t.value for t in MemoryType]
CONSOLIDATE_THRESHOLD = 10            # 记忆文件数 ≥ 此值时触发合并
MEMORY_FULL_LIST_THRESHOLD = 20      # 记忆总数低于此值时跳过向量检索，全量注入 prompt
