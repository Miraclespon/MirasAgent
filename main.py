import copy

from config import client, MODEL
from memory.config import MAX_REACTIVE_RETRIES
from tools import TOOLS, ToolManager
from hooks import hooks_registry, load_defaults, Event
from prompt import update_context, get_system_prompt
from memory import extract_memories, consolidate_memories
from compact import tool_result_budget, estimate_size
from memory import ContextCompressor
from task import should_run_background, start_background_task, collect_background_results
from multi_agent import lead_handle_inbox

from utils.utils import execute_tool, create_xml

from config import (BUILTIN_SKILLS_DIR, SKILLS_INDEX_DIR, EMBED_MODEL_PATH,
                    RERANK_MODEL_PATH, EMBED_BACKEND, RERANK_BACKEND)
from prompt.prompt import get_builder
from model.embedders import RemoteEmbedder
from model.rerankers import RemoteReranker
from skills.skill_encoder import LocalEmbedder
from skills.skill_reranker import LocalReranker
from skills.skill_router import SkillRouter


def agent_loop(messages: list, context: dict):
    reactive_retries = 0
    rounds_since_todo = 0
    todo_list_flag = False
    # 从运行时上下文组装 system prompt（含 skills、memory 索引等）

    # Initialize SkillRouter and inject into PromptBuilder (once)
    _skill_router_initialized = False
    if not _skill_router_initialized:
        if EMBED_BACKEND == "remote":
            from config import EMBED_API_URL, EMBED_API_KEY, EMBED_MODEL_NAME, EMBED_API_FORMAT
            embedder = RemoteEmbedder(EMBED_API_URL, EMBED_API_KEY, EMBED_MODEL_NAME, api_format=EMBED_API_FORMAT)
        else:
            embedder = LocalEmbedder(str(EMBED_MODEL_PATH))

        if RERANK_BACKEND == "remote":
            from config import RERANK_API_URL, RERANK_API_KEY, RERANK_MODEL_NAME
            reranker = RemoteReranker(RERANK_API_URL, RERANK_API_KEY, RERANK_MODEL_NAME)
        elif RERANK_BACKEND == "llm":
            from config import client, MODEL
            def llm_call(prompt):
                resp = client.messages.create(model=MODEL, max_tokens=1024,
                                              messages=[{"role": "user", "content": prompt}])
                return resp.content[0].text
            from model.rerankers import LLMReranker
            reranker = LLMReranker(llm_call)
        else:
            reranker = LocalReranker(str(RERANK_MODEL_PATH))

        router = SkillRouter(
            embedder=embedder, reranker=reranker,
            builtin_dir=str(BUILTIN_SKILLS_DIR), index_dir=str(SKILLS_INDEX_DIR),
        )
        router.startup()

        builder = get_builder()
        builder.set_skill_provider(router.route)
        builder.set_skill_map(router._skill_map)

        _skill_router_initialized = True

    compressor = ContextCompressor()

    while True:
        system = get_system_prompt(context)
        inbox_lines = lead_handle_inbox(route_protocol=True)
        if inbox_lines:
            messages.append({"role": "user",
                             "content": create_xml("Inbox", lines=inbox_lines)})
        # 压缩前先深拷贝一份，用于 turn 结束后提取记忆
        pre_compress = copy.deepcopy(messages)

        # 上下文管理：L1-L3 统一入口
        messages[:] = compressor.compress(messages)

        # 处理长任务时，提醒 LLM 更新 todo 状态
        if rounds_since_todo >= 3 and todo_list_flag and messages:
            reminder_content = "Update your todos."
            messages.append({"role": "user", "content": create_xml("Reminder", reminder_content)})
            rounds_since_todo = 0
            todo_list_flag = False

        # ---- API 调用 ----
        # [hooks observe] ON_LLM_START 调用
        hooks_registry.observe(Event.ON_LLM_START, system=system, messages=messages)
        try:
            response = client.messages.create(
                model=MODEL,
                system=system,
                messages=messages,
                tools=TOOLS,
                max_tokens=16000,
            )
            reactive_retries = 0
            # [hooks observe] ON_LLM_END 调用
            hooks_registry.observe(Event.ON_LLM_END, system=system, messages=messages, response=response)
        except Exception as e:
            # [hooks observe] ON_LLM_ERROR 调用
            hooks_registry.observe(Event.ON_LLM_ERROR, error=e)
            # 上下文增长速度快于压缩触发速度时，采用应急压缩后重试
            if ("prompt_too_long" in str(e).lower() or "too many tokens" in str(
                    e).lower()) and reactive_retries < MAX_REACTIVE_RETRIES:
                print("[reactive compact]")
                messages[:] = compressor.reactive_compact(messages)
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
            # [hooks intercept] ON_STOP 调用
            force = hooks_registry.intercept(Event.ON_STOP, messages=messages)
            if force:
                messages.append({"role": "user", "content": force})
                continue
            # 多 Agent 场景：有活跃队友时不要退出，提醒 Lead 继续等待
            from multi_agent import active_teammates
            if any(active_teammates.values()):
                reminder_content = ("You have active teammates. Wait for their protocol messages in inbox. Do NOT end "
                                    "the turn.")
                messages.append({"role": "user",
                                 "content": create_xml("Reminder", reminder_content)})
                continue

            # 从本轮对话中提取新记忆 + 合并整理
            extract_memories(pre_compress)
            consolidate_memories()
            return

        # 如果之前触发了 todo_write，则增加计数
        if todo_list_flag:
            rounds_since_todo += 1

        results = []
        compact_happened = False
        mgr = ToolManager()

        # 处理 tool_use
        for block in response.content:
            if block.type != "tool_use":
                continue


            # [hooks intercept] PRE_TOOL_USE 调用
            blocked = hooks_registry.intercept(Event.PRE_TOOL_USE, block=block)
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
            else:  # 同步工具调用
                # [hooks intercept] ON_TOOL_START 调用
                hooks_registry.observe(Event.ON_TOOL_START, block=block)
                try:
                    result = execute_tool(block, mgr)
                except Exception as e:
                    # [hooks intercept] ON_TOOL_ERROR 调用
                    hooks_registry.observe(Event.ON_TOOL_ERROR, block=block, error=e)
                    raise
                # 如果工具调用是 todo_write，则标记为 todo_list_flag
                if block.name == "todo_write":
                    todo_list_flag = True

                # 如果工具调用是 compact，压缩后直接重试，不追加 tool_result
                if block.name == "compact":
                    if result.status == "success" and result.result == "[COMPACT_TRIGGER]":
                        messages[:] = compressor.compress(messages, force_level="deep")
                        compact_happened = True
                        break

                # Build content from ToolResult
                if result.ext_data.get("truncated"):
                    hint = f"[Output truncated: showing {result.ext_data['output_lines']}/{result.ext_data['total_lines']} lines]\n"
                    content = hint + str(result.result)
                else:
                    content = str(result.result)

                # [hooks intercept] ON_TOOL_END 调用
                hooks_registry.observe(Event.ON_TOOL_END, block=block, result=result)
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": content})

        if compact_happened:
            continue  # 压缩后直接重试，跳过 tool_result 追加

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


if __name__ == "__main__":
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
        inbox_lines = lead_handle_inbox(route_protocol=True)
        print(f"  \033[35m[main] lead_handle_inbox returned {len(inbox_lines)} lines\033[0m")
        if inbox_lines:
            history.append({"role": "user",
                            "content": create_xml("Inbox", lines=inbox_lines)})
            print(f"\n\033[33m[Inbox: {len(inbox_lines)} messages injected]\033[0m")
        print()
