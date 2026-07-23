"""工具调用观察者：日志、大输出告警、错误记录、审计日志。"""

from hooks.base import BaseHook
from hooks.event import Event


class ToolLoggerHook(BaseHook):
    """观察工具调用全生命周期，记录日志和审计。"""

    priority = 0

    def register(self, reg):
        reg.add_interceptor(Event.PRE_TOOL_USE, self.log_tool_use, self.priority)
        reg.add_observer(Event.ON_TOOL_START, self.on_tool_start, self.priority)
        reg.add_observer(Event.ON_TOOL_END, self.on_tool_end, self.priority)
        reg.add_observer(Event.ON_TOOL_ERROR, self.on_tool_error, self.priority)

    def log_tool_use(self, **kwargs):
        """记录即将执行的工具（拦截型但不阻断，仅打印日志）。"""
        block = kwargs.get("block")
        if block is None:
            return None
        args_preview = str(list(getattr(block, "input", {}).values())[:2])[:60]
        print(f"\033[90m[HOOK] {block.name}({args_preview})\033[0m")
        return None

    def on_tool_start(self, **kwargs):
        block = kwargs.get("block")
        if block is None:
            return
        print(f"\033[90m[HOOK] {block.name} executing\033[0m")

    def on_tool_end(self, **kwargs):
        block = kwargs.get("block")
        result = kwargs.get("result")
        if result is None:
            return
        output = str(result.result) if hasattr(result, "result") else str(result)
        if len(output) > 100000:
            print(f"\033[33m[HOOK] Large output from {block.name}: {len(output)} chars\033[0m")

        try:
            from audit.logger import write_audit
            tool_name = block.name if block else "unknown"
            args = getattr(block, "input", {}) or {}
            params_summary = ", ".join(f"{k}={str(v)[:50]}" for k, v in args.items())
            status = "ok" if getattr(result, "status", "error") == "success" else f"error: {str(getattr(result, 'result', ''))[:100]}"
            write_audit(tool_name, params_summary, status)
        except Exception:
            pass

    def on_tool_error(self, **kwargs):
        block = kwargs.get("block")
        error = kwargs.get("error")
        print(f"\033[31m[HOOK] {block.name} error: {error}\033[0m")
