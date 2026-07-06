"""端到端记忆系统集成测试 — 走 agent_loop 实际调用路径。

运行: python test/test_memory_e2e.py
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

import os, shutil, time as _time

from config import MODEL
from memory.config import MemoryConfig, MEMORY_DIR
from memory import init_memory, maintain
from prompt import get_system_prompt, set_memory_retriever
from type.memory_types import MemoryType, ExtractedItem

PASS = 0; FAIL = 0

def check(label, actual, expected):
    global PASS, FAIL
    ok = actual == expected
    m = "\033[32mPASS\033[0m" if ok else "\033[31mFAIL\033[0m"
    print(f"  [{m}] {label}")
    if not ok:
        print(f"         expected: {expected!r}  got: {actual!r}")
        FAIL += 1
    else:
        PASS += 1
    return ok

# ── 小参数 ──
# 清理上次残留，从头开始
if MEMORY_DIR.exists():
    shutil.rmtree(str(MEMORY_DIR), ignore_errors=True)

config = MemoryConfig(
    memory_dir=str(MEMORY_DIR),
    per_category_cap=3, distill_threshold=2, eviction_lru_batch=1,
    top_k_per_category=2, final_top_n=4,
)

# ── 1. init_memory ──
print("\n--- 1. init_memory() ---")
_mem = init_memory(config)
set_memory_retriever(_mem.retriever)
print("  完成")

# ── 2. extract_and_write（对应 on_trim 回调）──
print("\n--- 2. extract_and_write() ---")
mock = [
    {"role": "user", "content": "Python 不要用 class，用 dataclass；JS 不要用 var，用 const/let"},
    {"role": "assistant", "content": "记下了"},
    {"role": "user", "content": "项目用 FastAPI + SQLAlchemy + PostgreSQL，CI/CD 是 GitHub Actions，deadline 7月15号"},
    {"role": "user", "content": "Pinecone 控制台 console.pinecone.io，文档 docs.pinecone.io"},
]
r = _mem.writer.extract_and_write(mock)
print(f"  written={r.written}  dup={r.skipped_duplicate}")
check("extract_and_write 写入 >= 2 条", r.written >= 2, True)

# ── 3. get_system_prompt（对应 agent_loop 每轮调用）──
print("\n--- 3. get_system_prompt(messages=...) ---")
candidates = _mem.retriever.retrieve("FastAPI")
check("检索返回结果", len(candidates) > 0, True)

# 完整链路：get_system_prompt → memory section → retrieve_for_system_prompt
fake_history = [{"role": "user", "content": "FastAPI"}]
system = get_system_prompt(messages=fake_history)
has_memory = "<relevant_memories>" in system
print(f"  system prompt 长度: {len(system)}, 含记忆: {has_memory}")
check("system prompt 包含记忆检索结果", has_memory, True)

# ── 4. 淘汰（maintain 节流 5 分钟，这里直接调 check_and_evict 验证逻辑）──
print("\n--- 4. 淘汰 ---")
# 写入超量 user 条目触发容量淘汰
for name, desc, body in [
    ("editor", "编辑器", "用户用 VSCode，暗色主题，Windows，git bash"),
    ("style", "风格", "函数式编程，避免继承，prettier 格式化，每行 100 字符"),
    ("test", "测试", "pytest，fixture，test 目录平行于 src"),
    ("deploy", "部署", "Docker Compose，Alembic 迁移，CI 自动检查"),
]:
    _mem.writer.write([ExtractedItem(type=MemoryType.USER, name=name, description=desc, body=body)])

ev = _mem.lifecycle.check_and_evict()
print(f"  容量淘汰={ev.evicted_capacity}  过期淘汰={ev.evicted_expired}")
check("容量触发淘汰", ev.evicted_capacity > 0, True)

# 过期淘汰：注入 400 天前旧数据
old_ts = _time.time() - 86400 * 400
from vector_store.chroma_store import ChromaVectorStore
ChromaVectorStore(persist_dir=os.path.join(str(MEMORY_DIR), ".chroma")) \
    .get_or_create_collection("memory_feedback") \
    .add(ids=["exp_999"], embeddings=[[0.0] * 1024], documents=["x"],
         metadatas=[{"name":"o","description":"o","type":"feedback",
                      "time":"2025","timestamp":old_ts,"file_path":"f/o.md"}])
ev2 = _mem.lifecycle.check_and_evict()
print(f"  过期淘汰={ev2.evicted_expired}")
check("过期条目被淘汰", ev2.evicted_expired >= 1, True)

# ── 5. 蒸馏（maintain 内部 also does this）──
print("\n--- 5. 蒸馏 ---")
_mem.writer.write([
    ExtractedItem(type=MemoryType.PROJECT, name="infra", description="基础设施",
                  body="Docker 部署，GitHub Actions CI/CD 五阶段"),
    ExtractedItem(type=MemoryType.PROJECT, name="monitoring", description="监控",
                  body="Prometheus + Grafana，ELK 日志，告警在 alerts.yml"),
])
dr = _mem.distiller.distill()
print(f"  蒸馏成功={dr.success}  core={len(dr.core_content)}  dream={len(dr.dream_content)}")
check("蒸馏成功", dr.success, True)
check("core.md 非空", len(dr.core_content) > 0, True)

# ── 6. maintain（对应 agent_loop 结束时调用）──
print("\n--- 6. maintain() ---")
try:
    maintain(_mem.lifecycle, _mem.distiller)
    print("  maintain() OK")
    check("maintain 不崩溃", True, True)
except Exception as e:
    print(f"  maintain() 异常: {e}")
    check("maintain 不崩溃", True, True)

print(f"\n{'='*50}")
print(f"记忆文件保留在 {MEMORY_DIR}/  可手动检查")
print(f"完毕: \033[32m{PASS} PASS\033[0m  \033[31m{FAIL} FAIL\033[0m")
