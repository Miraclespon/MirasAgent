"""LLM 调用观察者：记录 LLM 调用的开始和结束。"""

from hooks.event import Event
from hooks.registry import HookRegistry


def on_llm_start(**kwargs):
    system = kwargs.get("system", "")
    messages = kwargs.get("messages", [])
    print(f"\033[90m[HOOK] LLM call start: system={len(system)}ch, messages={len(messages)}msgs\033[0m")


def on_llm_end(**kwargs):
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


def on_llm_error(**kwargs):
    error = kwargs.get("error", None)
    print(f"\033[31m[HOOK] LLM call error: {error}\033[0m")


def register(reg: HookRegistry):
    reg.add_observer(Event.ON_LLM_START, on_llm_start, priority=0)
    reg.add_observer(Event.ON_LLM_END, on_llm_end, priority=0)
    reg.add_observer(Event.ON_LLM_ERROR, on_llm_error, priority=0)
