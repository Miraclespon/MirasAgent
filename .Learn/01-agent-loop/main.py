import copy
from prompt import update_context
from config import client, MODEL, CONTEXT_LIMIT, MAX_REACTIVE_RETRIES
from tools import TOOLS, TOOL_HANDLERS
from hooks import load_hooks, trigger_hooks
from prompt import build_system as build_prompt_system, get_system_prompt
from memory import load_memories, extract_memories, consolidate_memories, read_memory_index
from compact import (
    tool_result_budget, snip_compact, micro_compact,
    compact_history, reactive_compact, estimate_size,
)


def build_system() -> str:
    # s09: memory index is always included in system prompt
    index = read_memory_index()
    memories_section = f"\n\nMemories available:\n{index}" if index else ""
    return (
        f"{build_prompt_system()}"
        f"{memories_section}\n"
        "Relevant memories are injected below. Respect user preferences from memory.\n"
        "When the user says 'remember' or expresses a clear preference, extract it as a memory."
    )


def agent_loop(messages: list,context: dict):
    reactive_retries = 0
    rounds_since_todo = 0
    todo_list_flag = False
    memory_turn = len(messages) - 1 if messages and isinstance(messages[-1].get("content"), str) else None
    memories_content = load_memories(messages)
    system = get_system_prompt(context)
    while True:
        pre_compress = copy.deepcopy(messages)

        # 上下文管理
        messages[:] = tool_result_budget(messages)
        messages[:] = snip_compact(messages)
        messages[:] = micro_compact(messages)

        # 如果仍然超出上下文限制，则进行LLM参与的上下文压缩
        if estimate_size(messages) > CONTEXT_LIMIT:
            print("[auto compact]")
            messages[:] = compact_history(messages)

        # 处理长任务时，提醒 LLM 更新 todo
        if rounds_since_todo >= 3 and todo_list_flag and messages:
            messages.append({"role": "user", "content": "<reminder>Update your todos.</reminder>"})
            rounds_since_todo = 0
            todo_list_flag = False

        try:
            request_messages = messages
            if (memories_content
                    and memory_turn is not None
                    and memory_turn < len(messages)):
                request_messages = copy.deepcopy(messages)
                request_messages[memory_turn] = {
                    **request_messages[memory_turn],
                    "content": memories_content + "\n\n" + request_messages[memory_turn]["content"],
                }
            response = client.messages.create(
                model=MODEL,
                system=system,
                messages=request_messages,
                tools=TOOLS,
                max_tokens=8000,
            )
            reactive_retries = 0
        except Exception as e:
            if ("prompt_too_long" in str(e).lower() or "too many tokens" in str(e).lower()) and reactive_retries < MAX_REACTIVE_RETRIES:
                print("[reactive compact]")
                messages[:] = reactive_compact(messages)
                reactive_retries += 1
                continue
            raise

        messages.append({
            "role": "assistant",
            "content": [block for block in response.content if block.type != "thinking"],
        })

        if response.stop_reason != "tool_use":
            force = trigger_hooks("Stop", messages)
            if force:
                messages.append({"role": "user", "content": force})
                continue
            # s09: extract memories after the turn ends
            extract_memories(pre_compress)
            consolidate_memories()
            return

        # 如果之前触发了todo_write，则增加 rounds_since_todo
        if todo_list_flag:
            rounds_since_todo += 1

        results = []

        # 处理 tool_use
        for block in response.content:
            if block.type != "tool_use":
                continue
            # hook: 工具调用前
            blocked = trigger_hooks("PreToolUse", block)
            if blocked:
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": str(blocked)})
                continue
            # 工具调用
            handler = TOOL_HANDLERS.get(block.name)
            output = handler.invoke(block.input) if handler else f"Unknown: {block.name}"

            # 如果工具调用是 todo_write，则标记为 todo_list_flag
            if block.name == "todo_write":
                todo_list_flag = True

            # 如果工具调用是 compact，则进行上下文压缩
            if block.name == "compact":
                messages[:] = compact_history(messages)
                results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": "[Compacted. Conversation history has been summarized.]",
                })
                messages.append({"role": "user", "content": results})
                break  # 结束当前 turn，用压缩后的上下文开始新一轮

            trigger_hooks("PostToolUse", block, output)
            results.append({"type": "tool_result", "tool_use_id": block.id, "content": output})

        messages.append({"role": "user", "content": results})

        # 更新 context 和 system
        context = update_context(context, messages)
        system = get_system_prompt(context)


if __name__ == "__main__":
    print("s10: system prompt — runtime assembly")
    print("Enter a question, press Enter to send. Type q to quit.\n")
    history = []
    context = update_context({}, [])
    while True:
        try:
            query = input("\033[36ms10 >> \033[0m")
        except (EOFError, KeyboardInterrupt):
            break
        if query.strip().lower() in ("q", "exit", ""):
            break
        history.append({"role": "user", "content": query})
        agent_loop(history, context)
        context = update_context(context, history)
        for block in history[-1]["content"]:
            if getattr(block, "type", None) == "text":
                print(block.text)
        print()
