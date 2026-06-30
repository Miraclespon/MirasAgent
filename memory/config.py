"""内存与压缩配置 — 所有可调参数集中管理。"""

from pathlib import Path
from config import WORKDIR

# ═══ 记忆存储路径 ═══
MEMORY_DIR = WORKDIR / ".memory"
MEMORY_DIR.mkdir(exist_ok=True)
MEMORY_INDEX = MEMORY_DIR / "MEMORY.md"
MEMORY_TYPES = ["user", "feedback", "project", "reference"]
CONSOLIDATE_THRESHOLD = 10            # 记忆文件数 ≥ 此值时触发合并

# ═══ L1: tool_result_budget — 单条消息的工具输出预算控制 ═══
TOOL_RESULT_BUDGET_BYTES = 200_000   # 最新消息中 tool_result 总大小上限
PERSIST_THRESHOLD = 30_000           # 小于此值不值得落盘，跳过
PERSIST_PREVIEW_CHARS = 2000         # <persisted-output> 标记中保留的预览字符数

# ═══ L2: compress_turn_to_text_only — 轮内工具链剥离 ═══
MAX_TOOL_RESULTS_BEFORE_L2 = 50      # 全历史 tool_result 总数 > 此值触发 L2

# ═══ L3: trim_summarize_inject — 裁剪旧轮次 + LLM摘要 + 注入 ═══
MAX_TURNS = 40                       # 轮数 > 此值触发 L3
TOKEN_RATIO = 0.8                    # token 数 > 模型窗口 × 此比例触发 L3
RETENTION_RATIO = 0.3                # 保留消息的 token 预算（模型窗口的 30%）
MIN_TRIM_TURNS = 3                   # 至少裁剪此轮数才值得调 LLM 做摘要
MIN_KEEP_TURNS = 2                   # 至少保留此轮数，否则退回 L2
TRIM_TEXT_LIMIT = 80_000             # 发给 summarizer LLM 的文本上限

# ═══ 应急压缩: reactive_compact — API 溢出后激进压缩 ═══
MAX_REACTIVE_RETRIES = 3             # 溢出后最大重试次数
REACTIVE_KEEP_TURNS = 5              # 应急模式保留最近几轮
