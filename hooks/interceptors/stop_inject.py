"""Agent 停止拦截器：打印本轮摘要，可返回 force 消息强制继续。"""

from hooks.event import Event
from hooks.registry import HookRegistry


def summary_hook(**kwargs) -> str | None:
    """Agent 即将停止时触发。目前只打印统计，不阻断停止。"""
    messages = kwargs.get("messages", [])
    tool_count = sum(
        1 for m in messages
        for b in (m.get("content") if isinstance(m.get("content"), list) else [])
        if isinstance(b, dict) and b.get("type") == "tool_result"
    )
    print(f"\033[90m[HOOK] Stop: session used {tool_count} tool calls\033[0m")
    return None  # 不阻断停止


def register(reg: HookRegistry):
    reg.add_interceptor(Event.ON_STOP, summary_hook, priority=0)
