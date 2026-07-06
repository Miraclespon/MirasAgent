"""模拟一次完整工具调用，展示所有 hooks 的输出。

运行: python test/simulate_hooks.py
"""

import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent.parent))

from hooks import Event, hooks_registry, load_defaults

# ═══ 1. 注册所有内置 hooks 到单例 registry ═══
load_defaults()

print("=" * 55)
print("  Hooks 工具模拟 — 观察所有事件的触发顺序")
print("=" * 55)

# ═══ 2. 构造模拟数据 ═══
class FakeBlock:
    name = "edit"
    input = {"path": "auth.py", "old_text": "from bcrypt ...", "new_text": "from argon2 ..."}
    type = "tool_use"
    id = "call_abc123"

class FakeResult:
    status = "success"
    result = "\n".join(f"line {i}: some content here" for i in range(1, 8))
    ext_data = {}

class FakeBigResult:
    status = "success"
    result = "x" * 120000
    ext_data = {}

class FakeUsage:
    input_tokens = 1500
    output_tokens = 600

class FakeResponse:
    stop_reason = "tool_use"
    usage = FakeUsage()

block = FakeBlock()
messages = [
    {"role": "user", "content": [{"type": "text", "text": "把 auth.py 的 bcrypt 换成 argon2"}]},
    {"role": "assistant", "stop_reason": "tool_use", "content": [
        {"type": "text", "text": "我来修改 auth.py。"},
        {"type": "tool_use", "name": "edit", "input": block.input, "id": block.id},
    ]},
]

# ═══ 3. 模拟一轮 agent loop 的工具调用 ═══
print()
print("─" * 55)
print("  3.1 ON_LLM_START (LLM 调用前)")
print("─" * 55)
hooks_registry.observe(Event.ON_LLM_START, system="你是一个编程助手", messages=messages)

print()
print("─" * 55)
print("  3.2 ON_LLM_END (LLM 返回)")
print("─" * 55)
hooks_registry.observe(Event.ON_LLM_END, system="你是一个编程助手", messages=messages, response=FakeResponse())

print()
print("─" * 55)
print("  3.3 PRE_TOOL_USE 拦截器 (权限检查)")
print("─" * 55)
reason = hooks_registry.intercept(Event.PRE_TOOL_USE, block=block)
if reason:
    print(f"  → 被阻断: {reason}")
else:
    print(f"  → 放行 (返回 None)")

print()
print("─" * 55)
print("  3.4 ON_TOOL_START (工具开始执行)")
print("─" * 55)
hooks_registry.observe(Event.ON_TOOL_START, block=block)

print()
print("─" * 55)
print("  3.5 ON_TOOL_END (正常完成, 小输出)")
print("─" * 55)
hooks_registry.observe(Event.ON_TOOL_END, block=block, result=FakeResult())

print()
print("─" * 55)
print("  3.6 ON_TOOL_END (正常完成, 大输出 >100K)")
print("─" * 55)
hooks_registry.observe(Event.ON_TOOL_END, block=block, result=FakeBigResult())

print()
print("─" * 55)
print("  3.7 ON_TOOL_ERROR (工具异常)")
print("─" * 55)
hooks_registry.observe(Event.ON_TOOL_ERROR, block=block, error=RuntimeError("磁盘空间不足"))

print()
print("─" * 55)
print("  3.8 ON_STOP (本轮结束)")
print("─" * 55)
hooks_registry.intercept(Event.ON_STOP, messages=messages)

print()
print("=" * 55)
print("  模拟结束。观察上方 hooks 输出:")
print("  - [HOOK] 灰色   = 观察型 hooks (日志、统计)")
print("  - [HOOK] 黄色   = 大输出告警")
print("  - [HOOK] 红色   = 工具异常")
print("  - [BLOCKED]      = 权限拦截 (本例 edit 工具不触发)")
print("=" * 55)
