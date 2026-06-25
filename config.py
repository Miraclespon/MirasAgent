import os
import threading
from pathlib import Path

from dotenv import load_dotenv
from anthropic import Anthropic

WORKDIR = Path.cwd()
SKILLS_DIR = WORKDIR / ".skills"
TRANSCRIPT_DIR = WORKDIR / ".transcripts"
TOOL_RESULTS_DIR = WORKDIR / ".task_outputs" / "tool-results"

load_dotenv(WORKDIR / '.env', override=True)

client = Anthropic(
    base_url=os.getenv('BASE_URL', 'https://api.deepseek.com/anthropic'),
    api_key=os.getenv('API_KEY'),
)

MODEL = os.getenv('MODEL_NAME', 'deepseek-v4-flash')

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
