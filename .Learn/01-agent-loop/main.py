import copy

from config import client, MODEL, CONTEXT_LIMIT, MAX_REACTIVE_RETRIES
from tools import TOOLS, TOOL_HANDLERS
from hooks import load_hooks, trigger_hooks
from prompt import update_context, get_system_prompt
from memory import extract_memories, consolidate_memories
from compact import (
    tool_result_budget, snip_compact, micro_compact,
    compact_history, reactive_compact, estimate_size,
)
from task import should_run_background, start_background_task, collect_background_results
from mutil_agent import lead_handle_messages

from utils import execute_tool


def agent_loop(messages: list, context: dict):
    reactive_retries = 0
    rounds_since_todo = 0
    todo_list_flag = False

    # 从运行时上下文组装 system prompt（含 skills、memory 索引等）
    system = get_system_prompt(context)

    # 注入收件箱消息到本轮上下文
    inbox_lines = lead_handle_messages()
    if inbox_lines:
        messages.append({"role": "user",
                         "content": "[Inbox]\n" + "\n".join(inbox_lines)})

    while True:
        # 压缩前先深拷贝一份，用于 turn 结束后提取记忆
        pre_compress = copy.deepcopy(messages)

        # 上下文管理：L0-L2 无 LLM 参与
        messages[:] = tool_result_budget(messages)
        messages[:] = snip_compact(messages)
        messages[:] = micro_compact(messages)

        # 如果仍然超出上下文限制，则进行 LLM 参与的上下文压缩
        if estimate_size(messages) > CONTEXT_LIMIT:
            print("[auto compact]")
            messages[:] = compact_history(messages)

        # 处理长任务时，提醒 LLM 更新 todo 状态
        if rounds_since_todo >= 3 and todo_list_flag and messages:
            messages.append({"role": "user", "content": "<reminder>Update your todos.</reminder>"})
            rounds_since_todo = 0
            todo_list_flag = False

        # ---- API 调用 ----
        try:
            response = client.messages.create(
                model=MODEL,
                system=system,
                messages=messages,
                tools=TOOLS,
                max_tokens=8000,
            )
            reactive_retries = 0
        except Exception as e:
            # 上下文增长速度快于压缩触发速度时，采用应急压缩后重试
            if ("prompt_too_long" in str(e).lower() or "too many tokens" in str(
                    e).lower()) and reactive_retries < MAX_REACTIVE_RETRIES:
                print("[reactive compact]")
                messages[:] = reactive_compact(messages)
                reactive_retries += 1
                continue
            raise

        # 去除 thinking 块，但至少保留一个 non-thinking 块避免空 content
        filtered = [block for block in response.content if block.type != "thinking"]
        if not filtered:
            filtered = [block for block in response.content if block.type == "text"] or response.content[:1]
        messages.append({"role": "assistant", "content": filtered})

        # 模型不再需要工具调用 → 本轮结束
        if response.stop_reason != "tool_use":
            force = trigger_hooks("Stop", messages)
            if force:
                messages.append({"role": "user", "content": force})
                continue
            # 从本轮对话中提取新记忆 + 合并整理
            extract_memories(pre_compress)
            consolidate_memories()
            return

        # 如果之前触发了 todo_write，则增加计数
        if todo_list_flag:
            rounds_since_todo += 1

        results = []

        # 处理 tool_use
        for block in response.content:
            if block.type != "tool_use":
                continue

            # hook：工具调用前（权限检查等）
            blocked = trigger_hooks("PreToolUse", block)
            if blocked:
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": str(blocked)})
                continue

            # 工具调用
            # 后台任务？
            if should_run_background(block.name, block.input):
                bg_id = start_background_task(block)
                results.append({"type": "tool_result",
                                "tool_use_id": block.id,
                                "content": f"[Background task {bg_id} started] "
                                           f"Command: {block.input.get('command', '')}. "
                                           f"Result will be available when complete."})
            else: # 同步工具调用
                output = execute_tool(block)
                # print(str(output)[:200])
                # 如果工具调用是 todo_write，则标记为 todo_list_flag
                if block.name == "todo_write":
                    todo_list_flag = True

                # 如果工具调用是 compact，则进行上下文压缩并结束本轮
                if block.name == "compact":
                    messages[:] = compact_history(messages)
                    results.append({
                        "type": "tool_result",
                        "tool_use_id": block.id,
                        "content": "[Compacted. Conversation history has been summarized.]",
                    })
                    messages.append({"role": "user", "content": results})
                    break


                # hook：工具调用后（日志、大输出告警等）
                trigger_hooks("PostToolUse", block, output)
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": output})

        user_content = list(results)
        bg_notifications = collect_background_results()
        if bg_notifications:
            for notif in bg_notifications:
                user_content.append({"type": "text", "text": notif})
            print(f"  \033[32m[inject] {len(bg_notifications)} background "
                  f"notification(s)\033[0m")
        messages.append({"role": "user", "content": user_content})
        # 每轮结束后更新 context 和 system prompt（skills、记忆索引可能已变化）
        context = update_context(context, messages)
        system = get_system_prompt(context)


if __name__ == "__main__":
    load_hooks()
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
        # 检查收件箱：路由协议消息，注入摘要到 history
        inbox_lines = lead_handle_messages()
        if inbox_lines:
            history.append({"role": "user",
                            "content": "[Inbox]\n" + "\n".join(inbox_lines)})
            print(f"\n\033[33m[Inbox: {len(inbox_lines)} messages injected]\033[0m")
        print()
