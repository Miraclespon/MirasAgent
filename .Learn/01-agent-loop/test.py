from task import *
from prompt import *

def test_prompt():
    print("[system prompt]")
    history = []
    context = update_context({}, [])
    print(get_system_prompt(context))

def test_task():
    # 创建有依赖的任务
    schema = create_task("setup database schema")
    endpoints = create_task("create API endpoints", blockedBy=[schema.id])
    tests = create_task("write tests", blockedBy=[endpoints.id])
    docs = create_task("write docs", blockedBy=[schema.id])

    # Agent 认领第一个可做的任务
    claim_task(schema.id)       # ✓ Claimed (无依赖)
    complete_task(schema.id)    # ✓ Completed → 解锁 endpoints, docs

    claim_task(endpoints.id)    # ✓ Claimed (schema 已完成)
    complete_task(endpoints.id) # ✓ Completed → 解锁 tests

    claim_task(docs.id)         # ✓ Claimed (schema 已完成)
    complete_task(docs.id)      # ✓ Completed

    claim_task(tests.id)        # ✓ Claimed (endpoints 已完成)
    complete_task(tests.id)     # ✓ Completed

if __name__ == "__main__":
    test_task()