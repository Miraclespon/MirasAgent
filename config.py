import os
import threading
from pathlib import Path

from dotenv import load_dotenv
from model.llm import client, MODEL, chat

WORKDIR = Path(__file__).parent.resolve()
SKILLS_DIR = WORKDIR / ".skills"
TRANSCRIPT_DIR = WORKDIR / ".transcripts"
TOOL_RESULTS_DIR = WORKDIR / ".task_outputs" / "tool-results"

load_dotenv(WORKDIR / '.env', override=True)

# -------------------------skill router-------------------
# 本地模型（回退方案）
EMBED_MODEL_PATH = WORKDIR / ".model" / "SkillRouter-Embedding-0.6B"
RERANK_MODEL_PATH = WORKDIR / ".model" / "SkillRouter-Reranker-0.6B"

# 远程 Embedding API（优先使用）
EMBED_API_URL = os.getenv("EMBED_API_URL", "https://api.siliconflow.cn/v1/embeddings")
EMBED_API_KEY = os.getenv("EMBED_API_KEY", "")
EMBED_MODEL_NAME = os.getenv("EMBED_MODEL_NAME", "BAAI/bge-large-zh-v1.5")
EMBED_BACKEND = os.getenv("EMBED_BACKEND", "remote")  # "remote" | "local"
EMBED_API_FORMAT = os.getenv("EMBED_API_FORMAT", "openai")  # "openai" | "dashscope"

# 远程 Reranker
RERANK_BACKEND = os.getenv("RERANK_BACKEND", "llm")  # "remote" | "llm" | "local"
RERANK_API_URL = os.getenv("RERANK_API_URL", "")
RERANK_API_KEY = os.getenv("RERANK_API_KEY", "")
RERANK_MODEL_NAME = os.getenv("RERANK_MODEL_NAME", "qwen3-rerank")

SKILLS_INDEX_DIR = WORKDIR / ".skills_index"
BUILTIN_SKILLS_DIR = SKILLS_DIR
CUSTOM_SKILLS_DIR = WORKDIR / ".skills_custom"


# context compaction
CONTEXT_LIMIT = 50000
KEEP_RECENT = 3
PERSIST_THRESHOLD = 30000
MAX_REACTIVE_RETRIES = 3

# memory
MEMORY_DIR = WORKDIR / ".memory"
MEMORY_DIR.mkdir(exist_ok=True)
MEMORY_INDEX = MEMORY_DIR / "MEMORY.md"
MEMORY_TYPES = ["user", "feedback", "project", "reference"]
CONSOLIDATE_THRESHOLD = 10

# -------------------------task-------------------
TASKS_DIR = WORKDIR / ".tasks"
TASKS_DIR.mkdir(exist_ok=True)

# background task
_bg_counter = 0
background_tasks: dict[str, dict] = {}   # bg_id → {tool_use_id, command, status}
background_results: dict[str, str] = {}   # bg_id → output
background_lock = threading.Lock()

# -------------------multi-agent-------------------
MAILBOX_DIR = WORKDIR / ".mailbox"
MAILBOX_DIR.mkdir(exist_ok=True)
# Track spawned teammates
active_teammates: dict[str, bool] = {}
_SUB_TOOL_NAMES = {"bash", "read_file", "write_file", "edit_file", "glob", "grep", "send_message", "submit_plan", "submit_result", "complete_task", "list_tasks", "get_task"}
# idle
IDLE_POLL_INTERVAL = 5   # seconds
IDLE_TIMEOUT = 60         # seconds
