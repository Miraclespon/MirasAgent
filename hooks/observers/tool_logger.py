"""工具调用观察者：日志、大输出告警、错误记录。"""

from hooks.event import Event
from hooks.registry import HookRegistry


def log_tool_use(**kwargs):
    """记录即将执行的工具及其参数（拦截型，优先级 0，先于权限检查打印，不阻断）"""
    block = kwargs.get("block")
    if block is None:
        return None
    args_preview = str(list(getattr(block, "input", {}).values())[:2])[:60]
    print(f"\033[90m[HOOK] {block.name}({args_preview})\033[0m")
    return None  # 不阻断，让后续拦截器继续


def on_tool_start(**kwargs):
    block = kwargs.get("block")
    if block is None:
        return
    print(f"\033[90m[HOOK] {block.name} executing\033[0m")


def on_tool_end(**kwargs):
    """工具执行结束，检查是否有大输出"""
    block = kwargs.get("block")
    result = kwargs.get("result")
    if result is None:
        return
    output = str(result.result) if hasattr(result, "result") else str(result)
    if len(output) > 100000:
        print(f"\033[33m[HOOK] Large output from {block.name}: {len(output)} chars\033[0m")

    # ── 审计日志 ──
    try:
        from audit.logger import write_audit
        tool_name = block.name if block else "unknown"
        args = getattr(block, "input", {}) or {}
        params_summary = ", ".join(f"{k}={str(v)[:50]}" for k, v in args.items())
        status = "ok" if getattr(result, "status", "error") == "success" else f"error: {str(getattr(result, 'result', ''))[:100]}"
        write_audit(tool_name, params_summary, status)
    except Exception:
        pass


def on_tool_error(**kwargs):
    block = kwargs.get("block")
    error = kwargs.get("error")
    print(f"\033[31m[HOOK] {block.name} error: {error}\033[0m")


def register(reg: HookRegistry):
    reg.add_interceptor(Event.PRE_TOOL_USE, log_tool_use, priority=0)
    reg.add_observer(Event.ON_TOOL_START, on_tool_start, priority=0)
    reg.add_observer(Event.ON_TOOL_END, on_tool_end, priority=0)
    reg.add_observer(Event.ON_TOOL_ERROR, on_tool_error, priority=0)
