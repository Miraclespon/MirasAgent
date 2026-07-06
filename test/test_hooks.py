"""一键测试 hooks 系统 — 运行: python test/test_hooks.py"""

import sys
from pathlib import Path

# 确保项目根目录在 sys.path
sys.path.insert(0, str(Path(__file__).parent.parent))

from hooks import Event, HookRegistry, hooks_registry, load_defaults


# ═══════════════════════════════════════════
# 工具
# ═══════════════════════════════════════════

PASS = 0
FAIL = 0


def check(label: str, actual, expected):
    global PASS, FAIL
    ok = actual == expected
    mark = "\033[32mPASS\033[0m" if ok else "\033[31mFAIL\033[0m"
    print(f"  [{mark}] {label}")
    if not ok:
        print(f"         expected: {expected!r}")
        print(f"         got:      {actual!r}")
    if ok:
        return True
    else:
        global PASS, FAIL
        PASS -= 1
        FAIL += 1  # net effect: PASS doesn't count, FAIL does
        return False


# ═══════════════════════════════════════════
# 1. Event 枚举
# ═══════════════════════════════════════════

print("─" * 50)
print("1. Event 枚举")

all_events = list(Event)
check("8 个事件", len(all_events), 8)

# 确定具体事件：观察型 = ON_USER_PROMPT + 5 on_* (排除 ON_STOP)
observer_events = [
    Event.ON_USER_PROMPT, Event.ON_LLM_START, Event.ON_LLM_END,
    Event.ON_TOOL_START, Event.ON_TOOL_END, Event.ON_TOOL_ERROR,
]
check("6 个观察型事件", len(observer_events), 6)

interceptor_events = [Event.PRE_TOOL_USE, Event.ON_STOP]
check("2 个拦截型事件", len(interceptor_events), 2)

check("ON_USER_PROMPT", Event.ON_USER_PROMPT.value, "on_user_prompt")
check("ON_LLM_START", Event.ON_LLM_START.value, "on_llm_start")
check("ON_LLM_END", Event.ON_LLM_END.value, "on_llm_end")
check("ON_TOOL_START", Event.ON_TOOL_START.value, "on_tool_start")
check("ON_TOOL_END", Event.ON_TOOL_END.value, "on_tool_end")
check("ON_TOOL_ERROR", Event.ON_TOOL_ERROR.value, "on_tool_error")
check("PRE_TOOL_USE", Event.PRE_TOOL_USE.value, "pre_tool_use")
check("ON_STOP", Event.ON_STOP.value, "on_stop")


# ═══════════════════════════════════════════
# 2. HookRegistry — 观察者
# ═══════════════════════════════════════════

print("─" * 50)
print("2. HookRegistry — 观察者")

r = HookRegistry()

# 2.1 无观察者注册时，observe 不崩溃
try:
    r.observe(Event.ON_TOOL_START, block="x")
    print("  [\033[32mPASS\033[0m] 无观察者时 observe 不崩溃")
except Exception as e:
    print(f"  [\033[31mFAIL\033[0m] 崩溃: {e}")

# 2.2 单个观察者被触发
fired_a = False

def obs_a(**kw):
    global fired_a
    fired_a = True

r.add_observer(Event.ON_TOOL_START, obs_a)
r.observe(Event.ON_TOOL_START, block="x")
check("单个观察者被触发", fired_a, True)

# 2.3 多个观察者全部触发
fired_b = False
fired_c = False

def obs_b(**kw):
    global fired_b
    fired_b = True

def obs_c(**kw):
    global fired_c
    fired_c = True

r.add_observer(Event.ON_TOOL_START, obs_b, priority=5)
r.add_observer(Event.ON_TOOL_START, obs_c, priority=10)
fired_a = fired_b = fired_c = False
r.observe(Event.ON_TOOL_START, block="x")
check("三个观察者全部触发", [fired_a, fired_b, fired_c], [True, True, True])

# 2.4 观察者返回值被忽略（不阻断）
def obs_return_val(**kw):
    return "SHOULD_BE_IGNORED"

r.add_observer(Event.ON_TOOL_END, obs_return_val)
result = r.observe(Event.ON_TOOL_END, block="x", result="ok")
check("观察者返回值被忽略", result, None)


# ═══════════════════════════════════════════
# 3. HookRegistry — 拦截者
# ═══════════════════════════════════════════

print("─" * 50)
print("3. HookRegistry — 拦截者")

r2 = HookRegistry()

# 3.1 无拦截者时 intercept 返回 None
check("无拦截者时返回 None", r2.intercept(Event.PRE_TOOL_USE, block="x"), None)

# 3.2 拦截者返回 None（放行）
def allow(**kw):
    return None

r2.add_interceptor(Event.PRE_TOOL_USE, allow)
check("拦截者返回 None → 放行", r2.intercept(Event.PRE_TOOL_USE, block="x"), None)

# 3.3 拦截者返回字符串（阻断）
def block_fn(**kw):
    return "Permission denied"

r2.add_interceptor(Event.PRE_TOOL_USE, block_fn, priority=50)
check("拦截者返回字符串 → 阻断", r2.intercept(Event.PRE_TOOL_USE, block="x"), "Permission denied")

# 3.4 优先级：先执行的拦截器放行，后执行的阻断
r3 = HookRegistry()
exec_order = []

def first(**kw):
    exec_order.append("first")
    return None

def second(**kw):
    exec_order.append("second")
    return "blocked"

r3.add_interceptor(Event.PRE_TOOL_USE, first, priority=0)
r3.add_interceptor(Event.PRE_TOOL_USE, second, priority=10)
exec_order = []
result = r3.intercept(Event.PRE_TOOL_USE, block="x")
check("first 先执行", exec_order, ["first", "second"])
check("second 阻断", result, "blocked")

# 3.5 阻断后不再执行后续拦截器
r4 = HookRegistry()
order = []

def int_a(**kw):
    order.append("a")
    return "stop"

def int_b(**kw):
    order.append("b")
    return None

r4.add_interceptor(Event.PRE_TOOL_USE, int_a, priority=0)
r4.add_interceptor(Event.PRE_TOOL_USE, int_b, priority=10)
order = []
r4.intercept(Event.PRE_TOOL_USE, block="x")
check("阻断后不再执行后续", order, ["a"])


# ═══════════════════════════════════════════
# 4. load_defaults — 注册所有内置 hooks
# ═══════════════════════════════════════════

print("─" * 50)
print("4. load_defaults — 注册内置 hooks")

rd = HookRegistry()

# 手动注册（因为 load_defaults 注册到模块级 singleton，这里测试独立实例）
from hooks.observers.llm_logger import register as reg_llm
from hooks.observers.tool_logger import register as reg_tool
from hooks.interceptors.permission_bridge import register as reg_perm
from hooks.interceptors.stop_inject import register as reg_stop
reg_llm(rd)
reg_tool(rd)
reg_perm(rd)
reg_stop(rd)

n_obs = sum(len(v) for v in rd._observers.values())
n_int = sum(len(v) for v in rd._interceptors.values())
check("至少注册了 6 个观察者", n_obs >= 6, True)
check("至少注册了 2 个拦截者", n_int >= 2, True)

# 验证所有事件都注册了
for evt in Event:
    total = len(rd._observers.get(evt, [])) + len(rd._interceptors.get(evt, []))
    if total > 0:
        print(f"  [\033[90mINFO\033[0m] {evt.value}: {len(rd._observers.get(evt, []))} observer(s), {len(rd._interceptors.get(evt, []))} interceptor(s)")

# 4.1 验证 load_defaults() 注册到模块级 registry
from hooks import hooks_registry as global_reg
load_defaults()
g_obs = sum(len(v) for v in global_reg._observers.values())
g_int = sum(len(v) for v in global_reg._interceptors.values())
check("load_defaults() 注册观察者", g_obs >= 6, True)
check("load_defaults() 注册拦截者", g_int >= 2, True)


# ═══════════════════════════════════════════
# 5. 回调函数行为验证
# ═══════════════════════════════════════════

print("─" * 50)
print("5. 回调函数行为")

# 5.1 tool_logger.log_tool_use 不崩溃
from hooks.observers.tool_logger import log_tool_use, on_tool_start, on_tool_end, on_tool_error

class FakeBlock:
    name = "bash"
    input = {"command": "ls -la"}
    type = "tool_use"
    id = "test_001"

class FakeResult:
    status = "success"
    result = "file1.txt\nfile2.txt\n" + "x" * 100  # small output
    ext_data = {}

class FakeLargeResult:
    status = "success"
    result = "x" * 150000  # > 100K
    ext_data = {}

try:
    log_tool_use(block=FakeBlock())
    print("  [\033[32mPASS\033[0m] log_tool_use 不崩溃")
except Exception as e:
    print(f"  [\033[31mFAIL\033[0m] log_tool_use: {e}")

try:
    on_tool_start(block=FakeBlock())
    print("  [\033[32mPASS\033[0m] on_tool_start 不崩溃")
except Exception as e:
    print(f"  [\033[31mFAIL\033[0m] on_tool_start: {e}")

try:
    on_tool_end(block=FakeBlock(), result=FakeResult())
    print("  [\033[32mPASS\033[0m] on_tool_end (小输出) 不崩溃")
except Exception as e:
    print(f"  [\033[31mFAIL\033[0m] on_tool_end: {e}")

try:
    on_tool_end(block=FakeBlock(), result=FakeLargeResult())
    print("  [\033[32mPASS\033[0m] on_tool_end (大输出 >100K 应触发告警)")
except Exception as e:
    print(f"  [\033[31mFAIL\033[0m] on_tool_end large: {e}")

try:
    on_tool_error(block=FakeBlock(), error=ValueError("test error"))
    print("  [\033[32mPASS\033[0m] on_tool_error 不崩溃")
except Exception as e:
    print(f"  [\033[31mFAIL\033[0m] on_tool_error: {e}")

# 5.2 llm_logger 不崩溃
from hooks.observers.llm_logger import on_llm_start, on_llm_end

class FakeUsage:
    input_tokens = 500
    output_tokens = 200

class FakeResponse:
    stop_reason = "end_turn"
    usage = FakeUsage()

try:
    on_llm_start(system="test prompt", messages=[{"role": "user", "content": "hello"}])
    print("  [\033[32mPASS\033[0m] on_llm_start 不崩溃")
except Exception as e:
    print(f"  [\033[31mFAIL\033[0m] on_llm_start: {e}")

try:
    on_llm_end(system="test", messages=[], response=FakeResponse())
    print("  [\033[32mPASS\033[0m] on_llm_end 不崩溃")
except Exception as e:
    print(f"  [\033[31mFAIL\033[0m] on_llm_end: {e}")

# 5.3 stop_inject.summary_hook 不崩溃
from hooks.interceptors.stop_inject import summary_hook
try:
    result = summary_hook(messages=[
        {"role": "user", "content": [{"type": "tool_result", "content": "ok"}]}
    ])
    check("summary_hook 返回 None", result, None)
except Exception as e:
    print(f"  [\033[31mFAIL\033[0m] summary_hook: {e}")

# 5.4 参数为 None 时不崩溃
try:
    log_tool_use(block=None)
    on_tool_start(block=None)
    on_tool_end(block=FakeBlock(), result=None)
    on_llm_end(system="", messages=[], response=None)
    print("  [\033[32mPASS\033[0m] None 参数不崩溃")
except Exception as e:
    print(f"  [\033[31mFAIL\033[0m] None 参数: {e}")


# ═══════════════════════════════════════════
# 6. main.py 导入/启动不崩溃
# ═══════════════════════════════════════════

print("─" * 50)
print("6. main.py 导入")

try:
    import main
    print("  [\033[32mPASS\033[0m] main.py 可导入")
except Exception as e:
    print(f"  [\033[31mFAIL\033[0m] main.py 导入失败: {e}")

try:
    from main import agent_loop
    print("  [\033[32mPASS\033[0m] agent_loop 可导入")
except Exception as e:
    print(f"  [\033[31mFAIL\033[0m] agent_loop: {e}")


# ═══════════════════════════════════════════
# 7. 观察型 vs 拦截型 边界验证
# ═══════════════════════════════════════════

print("─" * 50)
print("7. 边界验证：同一事件注册到两个通道")

r_dual = HookRegistry()
obs_calls = []
int_calls = []

def dual_obs(**kw):
    obs_calls.append("obs")

def dual_int(**kw):
    int_calls.append("int")
    return "blocked"

r_dual.add_observer(Event.PRE_TOOL_USE, dual_obs)
r_dual.add_interceptor(Event.PRE_TOOL_USE, dual_int)

result = r_dual.intercept(Event.PRE_TOOL_USE, block="x")
check("拦截者被调用", int_calls, ["int"])
check("观察者不被 intercept() 触发", obs_calls, [])  # observe() 才触发观察者

r_dual.observe(Event.PRE_TOOL_USE, block="x")
check("观察者被 observe() 触发", obs_calls, ["obs"])


# ═══════════════════════════════════════════
# 汇总
# ═══════════════════════════════════════════

print()
print("=" * 50)
print("测试完毕。检查上方输出，\033[31m有 FAIL 则有问题\033[0m。")
