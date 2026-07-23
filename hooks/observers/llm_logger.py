"""LLM 调用观察者：记录 LLM 调用的开始、结束和错误。"""

from hooks.base import BaseHook
from hooks.event import Event


class LlmLoggerHook(BaseHook):
    """观察 LLM 调用生命周期，打印统计信息。"""

    priority = 0

    def register(self, reg):
        reg.add_observer(Event.ON_LLM_START, self.on_llm_start, self.priority)
        reg.add_observer(Event.ON_LLM_END, self.on_llm_end, self.priority)
        reg.add_observer(Event.ON_LLM_ERROR, self.on_llm_error, self.priority)

    def on_llm_start(self, **kwargs):
        system = kwargs.get("system", "")
        messages = kwargs.get("messages", [])
        print(f"\033[90m[HOOK] LLM call start: system={len(system)}ch, messages={len(messages)}msgs\033[0m")

    def on_llm_end(self, **kwargs):
        response = kwargs.get("response", None)
        if response is None:
            return
        reason = getattr(response, "stop_reason", "?")
        usage = getattr(response, "usage", None)
        report = f"[HOOK] LLM call end: stop_reason={reason}"
        if usage:
            input_tokens = getattr(usage, "input_tokens", 0)
            output_tokens = getattr(usage, "output_tokens", 0)
            report += f", in={input_tokens} out={output_tokens}"
        print(f"\033[90m{report}\033[0m")

    def on_llm_error(self, **kwargs):
        error = kwargs.get("error", None)
        print(f"\033[31m[HOOK] LLM call error: {error}\033[0m")
