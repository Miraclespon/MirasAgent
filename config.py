"""项目核心配置 — 跨模块共享的路径、API 密钥、模型客户端。"""

import os
from pathlib import Path

from dotenv import load_dotenv
from model.llm import client, MODEL, chat

# ═══ 工作目录 ═══
WORKDIR = Path(__file__).parent.resolve()
TRANSCRIPT_DIR = WORKDIR / ".transcripts"
TOOL_RESULTS_DIR = WORKDIR / ".task_outputs" / "tool-results"
TASKS_DIR = WORKDIR / ".tasks"

load_dotenv(WORKDIR / '.env', override=True)

# ═══ Skill Router ═══
SKILLS_DIR = WORKDIR / ".skills"
BUILTIN_SKILLS_DIR = SKILLS_DIR
CUSTOM_SKILLS_DIR = WORKDIR / ".skills_custom"
SKILLS_INDEX_DIR = WORKDIR / ".skills_index"

# 本地模型（回退方案）
EMBED_MODEL_PATH = WORKDIR / ".model" / "SkillRouter-Embedding-0.6B"
RERANK_MODEL_PATH = WORKDIR / ".model" / "SkillRouter-Reranker-0.6B"

# 远程 Embedding API
EMBED_API_URL = os.getenv("EMBED_API_URL", "https://api.siliconflow.cn/v1/embeddings")
EMBED_API_KEY = os.getenv("EMBED_API_KEY", "")
EMBED_MODEL_NAME = os.getenv("EMBED_MODEL_NAME", "BAAI/bge-large-zh-v1.5")
EMBED_BACKEND = os.getenv("EMBED_BACKEND", "remote")
EMBED_API_FORMAT = os.getenv("EMBED_API_FORMAT", "openai")

# 远程 Reranker
RERANK_BACKEND = os.getenv("RERANK_BACKEND", "llm")
RERANK_API_URL = os.getenv("RERANK_API_URL", "")
RERANK_API_KEY = os.getenv("RERANK_API_KEY", "")
RERANK_MODEL_NAME = os.getenv("RERANK_MODEL_NAME", "qwen3-rerank")

# ═══ 启动 ═══
VERBOSE_STARTUP = True
