"""Agent 停止拦截器：打印本轮摘要，可返回 force 消息强制继续。"""

from hooks.base import BaseHook, HookType
from hooks.event import Event


class StopInjectHook(BaseHook):
    """ON_STOP 拦截器：目前只打印统计，不阻断停止。"""

    hook_type = HookType.INTERCEPTOR
    priority = 0

    def events(self):
        return {Event.ON_STOP: self.handle}

    def handle(self, **kwargs) -> str | None:
        """Agent 即将停止时触发。返回 None 不阻断停止，返回 str 强制继续。"""
        messages = kwargs.get("messages", [])
        tool_count = sum(
            1 for m in messages
            for b in (m.get("content") if isinstance(m.get("content"), list) else [])
            if isinstance(b, dict) and b.get("type") == "tool_result"
        )
        print(f"\033[90m[HOOK] Stop: session used {tool_count} tool calls\033[0m")
        return None
