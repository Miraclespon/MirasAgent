from config import client, MODEL, VERBOSE_STARTUP
from compact.config import MAX_REACTIVE_RETRIES
from subagents import SubAgentSpec
from tools import TOOLS, ToolManager
from hooks import hooks_registry, load_defaults, Event
from prompt import get_system_prompt, set_memory_retriever
from compact import ContextCompressor
from memory import MemorySystem, maintain, init_memory
from task import should_run_background, start_background_task, collect_background_results
from multi_agent import lead_handle_inbox

from utils.utils import execute_tool, create_xml

from skills.skill_router import init_skill_router

from commands import handle as _cmd_handle


_memory_init_done = False
_mem: MemorySystem | None = None


# ═══ Prompt Cache helpers ═══
# Cache breakpoints: system + tools + history prefix are static across turns,
# so we mark them for server-side caching to save 90% on input token cost.

def _with_cache_system(system: str) -> list[dict]:
    """Wrap system prompt as a cached text block."""
    return [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]


def _with_cache_tools(tools: list[dict]) -> list[dict]:
    """Add cache_control to the last tool definition."""
    if not tools:
        return tools
    result = list(tools)
    result[-1] = {**result[-1], "cache_control": {"type": "ephemeral"}}
    return result


def _with_cache_messages(messages: list[dict], uncached_tail: int = 2) -> list[dict]:
    """Mark a cache breakpoint before the last N messages.

    Everything before the breakpoint is eligible for caching;
    the tail remains uncached since it changes every turn.
    """
    if len(messages) <= uncached_tail:
        return messages
    breakpoint_idx = len(messages) - uncached_tail
    msg = dict(messages[breakpoint_idx])
    content = msg.get("content", "")
    if isinstance(content, str):
        msg["content"] = [{"type": "text", "text": content,
                           "cache_control": {"type": "ephemeral"}}]
    elif isinstance(content, list) and content:
        msg["content"] = [b.model_dump() if hasattr(b, "model_dump") else b
                          for b in content]
        msg["content"][-1] = {**msg["content"][-1],
                              "cache_control": {"type": "ephemeral"}}
    result = list(messages)
    result[breakpoint_idx] = msg
    return result


def agent_loop(messages: list):
    global _memory_init_done, _mem
    if not _memory_init_done:
        def _log(msg: str):
            if VERBOSE_STARTUP:
                print(f"  \033[36m[init]\033[0m {msg}")

        _log("正在初始化 Skill Router...")
        init_skill_router()

        _log("正在初始化记忆系统...")
        _mem = init_memory()
        set_memory_retriever(_mem.retriever)

        _log("正在注册内置 Hooks...")
        load_defaults()

        _log("正在启动审计日志清理线程...")
        from audit.logger import cleanup_audit
        cleanup_audit()

        _log("正在清理过期检查点...")
        from checkpoint.manager import cleanup_checkpoints
        cleanup_checkpoints()

        _log("正在构建任务图索引...")
        from task.graph_index import get_graph
        get_graph().build_from_disk()

        _log("正在初始化子智能体系统...")
        from subagents import init_subagents
        init_subagents([
            SubAgentSpec(
                name="researcher",
                description="研究技术概念，搜索和整理信息，输出结构化摘要",
                role="analyst",
            ),
            SubAgentSpec(
                name="reviewer",
                description="编写和修改代码文件，实现具体功能",
                role="reviewer",
            ),
        ])


        _log("启动完成")
        _memory_init_done = True

    reactive_retries = 0
    rounds_since_todo = 0
    todo_list_flag = False
    # [context compact] 上下文管理
    compressor = ContextCompressor()

    # [context+memory]
    #  - 把消息切成两份——"要丢的旧消息"和"保留的新消息"
    #  - 丢掉之前，把旧消息传给 on_trim 回调
    #  - 回调调 LLM 从旧消息中提取记忆 → 写入 .md + 向量库
    compressor.on_trim(lambda msgs, _summary: _mem.writer.extract_and_write(msgs))

    while True:
        # [subagent results] 收集后台子智能体完成的结果
        from subagents.dispatcher import collect_results, pending_count
        subagent_results = collect_results()
        if subagent_results:
            for sid, result_text in subagent_results.items():
                # 将子智能体的结果插入到用户输入中
                messages.append({"role": "user",
                                 "content": f"<SubagentResult id=\"{sid}\">\n{result_text}\n</SubagentResult>"})
            print(f"  \033[95m[dispatch]\033[0m injected {len(subagent_results)} subagent result(s)")

        # [prompt] 获取系统 prompt
        inbox_lines = lead_handle_inbox(route_protocol=True)
        if inbox_lines:
            messages.append({"role": "user",
                             "content": create_xml("Inbox", lines=inbox_lines)})
        # [context compact] 上下文管理：L1-L3 统一入口
        messages[:] = compressor.compress(messages)

        # 处理长任务时，提醒 LLM 更新 todo 状态
        if rounds_since_todo >= 3 and todo_list_flag and messages:
            reminder_content = "Update your todos."
            messages.append({"role": "user", "content": create_xml("Reminder", reminder_content)})
            rounds_since_todo = 0
            todo_list_flag = False

        # [prompt + memory] 获取系统 prompt，内部自动注入记忆检索结果
        system = get_system_prompt(messages=messages)

        # ---- API 调用 ----
        # [hooks observe] ON_LLM_START 调用
        hooks_registry.observe(Event.ON_LLM_START, system=system, messages=messages)
        try:
            response = client.messages.create(
                model=MODEL,
                system=_with_cache_system(system),
                messages=_with_cache_messages(messages),
                tools=_with_cache_tools(TOOLS),
                max_tokens=16000,
            )
            reactive_retries = 0
            # [hooks observe] ON_LLM_END 调用
            hooks_registry.observe(Event.ON_LLM_END, system=system, messages=messages, response=response)
        except Exception as e:
            # [hooks observe] ON_LLM_ERROR 调用
            hooks_registry.observe(Event.ON_LLM_ERROR, error=e)
            # [context compact] 上下文增长速度快于压缩触发速度时，采用应急压缩后重试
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

        # 模型不再需要工具调用 → 检查任务完成情况
        if response.stop_reason != "tool_use":
            # [hooks intercept] ON_STOP 调用
            force = hooks_registry.intercept(Event.ON_STOP, messages=messages)
            if force:
                messages.append({"role": "user", "content": force})
                continue

            # 多 Agent 场景：有活跃队友时不要退出
            from multi_agent import active_teammates
            if any(active_teammates.values()):
                reminder_content = (
                    "You have active teammates. Wait for their protocol messages "
                    "in inbox. Do NOT end the turn."
                )
                messages.append({"role": "user", "content": create_xml("Reminder", reminder_content)})
                continue

            # 子智能体场景：有活跃 subagent 时不要退出
            from subagents.dispatcher import pending_count
            sub_pending = pending_count()
            if sub_pending > 0:
                reminder_content = (
                    f"You have {sub_pending} subagent(s) still running. "
                    "Wait for their results before ending the turn. "
                    "Results will appear as <SubagentResult> next turn."
                )
                messages.append({"role": "user", "content": create_xml("Reminder", reminder_content)})
                continue

            # ── finish gate: 任务未完成时拒绝结束 ──
            from task import list_tasks, TaskStatus
            active_tasks = list_tasks()
            incomplete = [
                t for t in active_tasks
                if t.status != TaskStatus.COMPLETED
            ]
            if incomplete:
                summary_lines = []
                for t in incomplete:
                    icon = {
                        TaskStatus.PENDING: "○",
                        TaskStatus.IN_PROGRESS: "●",
                        TaskStatus.BLOCKED: "🔒",
                    }.get(t.status, "?")
                    summary_lines.append(
                        f"  {icon} {t.id}: {t.subject} [{t.status.value}]"
                    )
                block_msg = (
                    "Cannot end turn: the following tasks are still incomplete.\n\n"
                    + "\n".join(summary_lines)
                    + "\n\nContinue working on them. Claim a task from <Ready> "
                      "or complete your current in-progress task.\n"
                      "To abandon irrelevant tasks, use list_tasks and delete_task."
                )
                messages.append({"role": "user", "content": block_msg})
                continue

            # All tasks completed — clean up and exit
            if active_tasks:
                from task import cleanup_completed
                group_ids = set(t.group_id for t in active_tasks)
                for gid in group_ids:
                    deleted = cleanup_completed(gid)
                    if deleted:
                        print(f"  \033[32m[cleanup] deleted {len(deleted)} completed tasks: "
                              f"{', '.join(deleted)}\033[0m")

            # [memory maintain]
            maintain(_mem.lifecycle, _mem.distiller)
            return

        # 如果之前触发了 todo_write，则增加计数
        if todo_list_flag:
            rounds_since_todo += 1

        results = []
        compact_happened = False
        tool_manager = ToolManager()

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
                # [hooks observe] ON_TOOL_START 调用
                hooks_registry.observe(Event.ON_TOOL_START, block=block)
                try:
                    # [tools] tool 调用
                    result = execute_tool(block, tool_manager)
                except Exception as e:
                    # [hooks observe] ON_TOOL_ERROR 调用
                    hooks_registry.observe(Event.ON_TOOL_ERROR, block=block, error=e)
                    raise
                # 如果工具调用是 todo_write，则标记为 todo_list_flag
                if block.name == "todo_write":
                    todo_list_flag = True

                # 如果工具调用是 compact，补占位 tool_result，标记后继续处理剩余工具，压缩延迟到循环后
                if block.name == "compact":
                    if result.status == "success" and result.result == "[COMPACT_TRIGGER]":
                        results.append({"type": "tool_result", "tool_use_id": block.id,
                                        "content": "[Content compacted]"})
                        compact_happened = True
                        continue

                # Build content from ToolResult
                if result.ext_data.get("truncated"):
                    hint = f"[Output truncated: showing {result.ext_data['output_lines']}/{result.ext_data['total_lines']} lines]\n"
                    content = hint + str(result.result)
                else:
                    content = str(result.result)

                # [hooks observe] ON_TOOL_END 调用
                hooks_registry.observe(Event.ON_TOOL_END, block=block, result=result)
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": content})

        user_content = list(results)
        bg_notifications = collect_background_results()
        if bg_notifications:
            for notif in bg_notifications:
                user_content.append({"type": "text", "text": notif})
            print(f"  \033[32m[inject] {len(bg_notifications)} background "
                  f"notification(s)\033[0m")
        messages.append({"role": "user", "content": user_content})

        # compact 延迟压缩：此时 messages 配对完整，压缩安全
        if compact_happened:
            messages[:] = compressor.compress(messages, force_level="deep")


if __name__ == "__main__":
    print("Enter a question (empty line to send). Type q to quit.\n")
    history = []
    while True:
        try:
            query = input("\033[36ms10 >> \033[0m")
        except (EOFError, KeyboardInterrupt):
            break
        if query.strip().lower() in ("q", "exit", ""):
            break
        # 检测粘贴的多行输入：stdin 还有缓冲数据则全部读取
        import sys
        try:
            import msvcrt
            if msvcrt.kbhit():
                remaining = sys.stdin.read()
                query = query + remaining.rstrip("\n")
        except ImportError:
            pass

        # ── CLI commands ──
        cmd_result = _cmd_handle(query, history)
        if cmd_result is not None:
            print(f"  {cmd_result}")
            continue

        history.append({"role": "user", "content": query})
        agent_loop(history)
        for block in history[-1]["content"]:
            if getattr(block, "type", None) == "text":
                print(f"\033[36m[main]\033[0m {block.text}")
        # 检查收件箱：路由协议消息，注入摘要到 history
        inbox_lines = lead_handle_inbox(route_protocol=True)
        print(f"  \033[35m[main] lead_handle_inbox returned {len(inbox_lines)} lines\033[0m")
        if inbox_lines:
            history.append({"role": "user",
                            "content": create_xml("Inbox", lines=inbox_lines)})
            print(f"\n\033[33m[Inbox: {len(inbox_lines)} messages injected]\033[0m")
        print()
