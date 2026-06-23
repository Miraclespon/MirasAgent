"""
Agent 流执行模块 —— 基于工具调用的多轮推理

提供流式输出、事件系统和完整的工具调用循环
"""
import json
import time
from typing import List, Dict, Any, Optional, Callable, Tuple

from core.cancel import AgentCancelledError
from core.models import LLMRequest, LLMModel
from core.message_utils import sanitize_claude_messages, compress_turn_to_text_only
from tools.base_tool import BaseTool, ToolResult
from common.log import logger
from common.i18n import t as _t

# 可选：修复非严格提供者返回的格式错误的 JSON 参数（例如长内容中未转义的引号）。
try:
    from json_repair import repair_json as _repair_json
    _HAS_JSON_REPAIR = True
except ImportError:
    _HAS_JSON_REPAIR = False


# 要持久化到对话历史中的模型"推理/思考"内容的最大字符数。
# 完整推理内容仍会实时流式传输到 UI（受其自身的 SSE/渲染限制）；
# 此限制仅控制存储在数据库中和回放到历史中的内容。
# 过长的推理内容对后续上下文没有帮助（LLM 从来不会看到 thinking 块）
# 且会使数据库膨胀。
# 与前端的 REASONING_RENDER_CAP 和 SSE 的 MAX_REASONING_STREAM_CHARS
# 保持一致，使存储/流式传输/显示三者匹配。
MAX_STORED_REASONING_CHARS = 4 * 1024  # 4 KB

# 当推理内容被截断时，在头部和尾部之间插入的标记。
_REASONING_TRUNCATE_MARKER = "\n\n... [reasoning truncated, {omitted} chars omitted] ...\n\n"


def _truncate_reasoning_for_storage(text: str) -> str:
    """将长推理内容截断为头部 + 尾部，中间加入省略标记。

    保留 MAX_STORED_REASONING_CHARS 的前后各一半，以便 UI 回放时
    既能显示初始的思维链也能显示最终结论，而无需存储中间
    通常非常庞大的全部内容。
    """
    if not text:
        return text
    if len(text) <= MAX_STORED_REASONING_CHARS:
        return text
    half = MAX_STORED_REASONING_CHARS // 2
    head = text[:half]
    tail = text[-half:]
    omitted = len(text) - len(head) - len(tail)
    return head + _REASONING_TRUNCATE_MARKER.format(omitted=omitted) + tail


def _parse_tool_args(args_str: str, finish_reason: Optional[str]) -> Tuple[dict, Optional[str]]:
    """解析工具参数的 JSON。返回 (args, error_msg)；成功时 error_msg 为 None。

    遇到 JSONDecodeError：首先检测截断（跳过修复，显示 max_tokens 提示）；
    否则尝试使用 json-repair 修复转义问题；最后回退到原始解码器错误。
    """
    if not args_str:
        return {}, None
    try:
        return json.loads(args_str), None
    except json.JSONDecodeError as e:
        if finish_reason in ("length", "max_tokens") or not args_str.rstrip().endswith("}"):
            return {}, "输出已截断（达到 max_tokens 限制）。请将内容拆分为多个工具调用中的更小数据块。"
        if _HAS_JSON_REPAIR:
            try:
                repaired = _repair_json(args_str, return_objects=True)
                if isinstance(repaired, dict):
                    logger.warning(f"工具参数 JSON 已修复（{len(args_str)} 字符）")
                    return repaired, None
            except Exception:
                pass
        return {}, f"工具参数中的 JSON 无效：{e.msg}"


class AgentStreamExecutor:
    """
    Agent 流执行器

    处理基于工具调用的多轮推理循环：
    1. LLM 生成响应（可能包含工具调用）
    2. 执行工具
    3. 将结果返回给 LLM
    4. 重复直到没有更多工具调用
    """

    def __init__(
            self,
            agent,  # Agent 实例
            model: LLMModel,
            system_prompt: str,
            tools: List[BaseTool],
            max_turns: int = 50,
            on_event: Optional[Callable] = None,
            messages: Optional[List[Dict]] = None,
            max_context_turns: int = 30,
            cancel_event=None,
    ):
        """
        初始化流执行器

        参数：
            agent: Agent 实例（用于访问上下文）
            model: LLM 模型
            system_prompt: 系统提示词
            tools: 可用工具列表
            max_turns: 最大轮次数
            on_event: 事件回调函数
            messages: 可选的现有消息历史（用于持久化对话）
            max_context_turns: 上下文中保留的最大对话轮次数
            cancel_event: 可选的 threading.Event，用于信号通知用户取消操作。
                在每个安全点（轮次边界、工具执行前、LLM 流式传输期间）检查。
                设置时会抛出 AgentCancelledError，由 run_stream 捕获以优雅终止。
        """
        self.agent = agent
        self.model = model
        self.system_prompt = system_prompt
        # 将工具列表转换为字典
        self.tools = {tool.name: tool for tool in tools} if isinstance(tools, list) else tools
        self.max_turns = max_turns
        self.on_event = on_event
        self.max_context_turns = max_context_turns
        self.cancel_event = cancel_event

        # 消息历史 —— 使用提供的消息或创建新列表
        self.messages = messages if messages is not None else []

        # 工具失败追踪，用于重试保护
        self.tool_failure_history = []  # (tool_name, args_hash, success) 元组列表

        # 追踪要发送的文件（由读取工具填充）
        self.files_to_send = []  # 文件元数据字典列表

    def _check_cancelled(self) -> None:
        """如果用户请求取消，抛出 AgentCancelledError。

        在安全点调用（轮次开始、工具调用之间、LLM 数据块之间）。
        调用开销很小：仅是一个 Event.is_set() 探测。
        """
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise AgentCancelledError("agent cancelled by user")

    def _handle_cancelled(self, partial_response: str) -> None:
        """在用户发起取消后清理 ``self.messages``。

        消息列表在到达此处时可能处于以下任一状态：
          (a) 最后一条消息是包含 tool_use 块的 assistant 消息，
              但匹配的 tool_result 尚未追加。
          (b) 最后一条消息是 assistant 纯文本回复（取消发生在
              下一轮开始之前）。
          (c) 最后一条消息是 user 的 tool_result 消息，我们在
              轮次之间取消。

        对于 (a)，我们必须合成 tool_result 块，否则下一次请求
        将无法通过 Claude/OpenAI 的严格配对验证。对于 (b)/(c)，
        状态已经有效，我们只需追加一条简短的取消说明，
        让用户和 LLM 都能清晰看到边界。
        """
        try:
            # 步骤 1：通过注入匹配的 tool_result 块来关闭末尾
            # assistant 消息中任何孤立的 tool_use。
            if self.messages and isinstance(self.messages[-1], dict) \
                    and self.messages[-1].get("role") == "assistant":
                last = self.messages[-1]
                content = last.get("content")
                if isinstance(content, list):
                    pending_tool_use_ids = [
                        block.get("id")
                        for block in content
                        if isinstance(block, dict) and block.get("type") == "tool_use"
                    ]
                    pending_tool_use_ids = [tid for tid in pending_tool_use_ids if tid]
                    if pending_tool_use_ids:
                        tool_result_blocks = [
                            {
                                "type": "tool_result",
                                "tool_use_id": tid,
                                "content": "此工具完成前已被用户取消。",
                                "is_error": True,
                            }
                            for tid in pending_tool_use_ids
                        ]
                        self.messages.append({
                            "role": "user",
                            "content": tool_result_blocks,
                        })
                        logger.info(
                            f"[Agent] 注入了 {len(tool_result_blocks)} 个取消 "
                            f"tool_result 块以保持消息历史有效"
                        )

            # 步骤 2：追加一个稳定的"已中断"标记，以便 LLM 在下一轮
            # 看到清晰的停止边界。
            self.messages.append({
                "role": "assistant",
                "content": [{"type": "text", "text": "_(已由用户取消)_"}],
            })
        except Exception as e:
            logger.warning(f"[Agent] _handle_cancelled 清理失败：{e}")

    def _emit_event(self, event_type: str, data: dict = None):
        """发送事件"""
        if self.on_event:
            try:
                self.on_event({
                    "type": event_type,
                    "timestamp": time.time(),
                    "data": data or {}
                })
            except Exception as e:
                logger.error(f"Event callback error: {e}")
    
    def _is_thinking_enabled(self) -> bool:
        """模型层的深度思考模式是否开启。

        镜像了 ``bridge.agent_bridge`` 在决定是否向模型发送
        ``thinking={"type": "enabled"}`` 时使用的全局开关。
        用于在所有渠道上的日志记录和推理更新事件发送。
        """
        from config import conf
        return bool(conf().get("enable_thinking", False))

    def _should_render_thinking_inline(self) -> bool:
        """是否应将直接嵌入在 ``content`` 中的 ``<think>...</think>`` 块
        （MiniMax、某些第三方代理）展示到渠道。

        只有 Web 控制台可以在可折叠面板中渲染它们。即时通讯渠道
        （微信/企业微信/钉钉/飞书）必须剥离它们，否则用户会在
        聊天中看到原始的 XML 标签。
        """
        from config import conf
        channel_type = getattr(self.model, 'channel_type', '') or ''
        return conf().get("enable_thinking", False) and channel_type == 'web'

    def _filter_think_tags(self, text: str) -> str:
        """
        处理某些 LLM 提供者（如 MiniMax）返回的内容中的 <think>...</think> 块。

        - 当允许内联思考渲染时（Web + thinking 已启用）：
          仅移除标签，保留内部内容。
        - 其他情况（即时通讯渠道，或全局禁用了 thinking）：
          完全移除标签及其内容。
        """
        if not text:
            return text
        import re
        if self._should_render_thinking_inline():
            text = re.sub(r'<think>', '', text)
            text = re.sub(r'</think>', '', text)
        else:
            text = re.sub(r'<think>[\s\S]*?</think>', '', text)
            # 同时去掉末尾未闭合的 <think> 标签（流式传输部分内容时）
            text = re.sub(r'<think>[\s\S]*$', '', text)
        return text

    def _hash_args(self, args: dict) -> str:
        """为工具参数生成一个简单的哈希值"""
        import hashlib
        # 对键进行排序以确保哈希一致性
        args_str = json.dumps(args, sort_keys=True, ensure_ascii=False)
        return hashlib.md5(args_str.encode()).hexdigest()[:8]
    
    def _check_consecutive_failures(self, tool_name: str, args: dict) -> Tuple[bool, str, bool]:
        """
        检查工具是否连续失败次数过多或使用相同参数被重复调用

        返回：
            (should_stop, reason, is_critical)
            - should_stop: 是否停止工具执行
            - reason: 停止原因
            - is_critical: 是否中止整个对话（8 次以上失败为 True）
        """
        args_hash = self._hash_args(args)
        
        # 统计同一工具+相同参数连续调用次数（包括成功和失败）
        # 这可以捕捉工具成功但 LLM 持续调用它的无限循环
        same_args_calls = 0
        for name, ahash, success in reversed(self.tool_failure_history):
            if name == tool_name and ahash == args_hash:
                same_args_calls += 1
            else:
                break  # 不同工具或参数，停止计数

        # 相同参数连续调用达到 5 次时停止（无论成功还是失败）
        if same_args_calls >= 5:
            return True, f"工具 '{tool_name}' 使用相同参数已被调用 {same_args_calls} 次，停止执行以防止无限循环。如果需要查看配置，结果已在之前的调用中返回。", False

        # 统计同一工具+相同参数的连续失败次数
        same_args_failures = 0
        for name, ahash, success in reversed(self.tool_failure_history):
            if name == tool_name and ahash == args_hash:
                if not success:
                    same_args_failures += 1
                else:
                    break  # 遇到首次成功时停止
            else:
                break  # 不同工具或参数，停止计数

        if same_args_failures >= 3:
            return True, f"工具 '{tool_name}' 使用相同参数连续失败 {same_args_failures} 次，停止执行以防止无限循环", False

        # 统计同一工具（任意参数）的连续失败次数
        same_tool_failures = 0
        for name, ahash, success in reversed(self.tool_failure_history):
            if name == tool_name:
                if not success:
                    same_tool_failures += 1
                else:
                    break  # 遇到首次成功时停止
            else:
                break  # 不同工具，停止计数

        # 硬性停止：8 次失败 —— 以关键消息中止
        if same_tool_failures >= 8:
            return True, _t(
                "抱歉，我没能完成这个任务。可能是我理解有误或者当前方法不太合适。\n\n建议你：\n• 换个方式描述需求试试\n• 把任务拆分成更小的步骤\n• 或者换个思路来解决",
                "Sorry, I couldn't complete this task. I may have misunderstood, or my current approach isn't quite right.\n\nYou could try:\n• Rephrasing your request\n• Breaking the task into smaller steps\n• Taking a different approach",
            ), True
        
        # 警告：6 次失败
        if same_tool_failures >= 6:
            return True, f"工具 '{tool_name}' 连续失败 {same_tool_failures} 次（使用不同参数），停止执行以防止无限循环", False
        
        return False, "", False
    
    def _record_tool_result(self, tool_name: str, args: dict, success: bool):
        """记录工具执行结果，用于失败追踪"""
        args_hash = self._hash_args(args)
        self.tool_failure_history.append((tool_name, args_hash, success))
        # 仅保留最近 50 条记录以避免内存膨胀
        if len(self.tool_failure_history) > 50:
            self.tool_failure_history = self.tool_failure_history[-50:]

    def run_stream(self, user_message: str) -> str:
        """
        执行流式推理循环

        参数：
            user_message: 用户消息

        返回：
            最终响应文本
        """
        # 记录用户消息及模型信息。截断非常长的消息（如注入的抄本/大型提示词）
        # 以保持日志可读性。
        thinking_enabled = self._is_thinking_enabled()
        thinking_label = " | 💭 thinking" if thinking_enabled else ""
        _log_msg = user_message if len(user_message) <= 500 else (
            user_message[:500] + f" …（+{len(user_message) - 500} 字符）"
        )
        logger.info(f"🤖 {self.model.model}{thinking_label} | 👤 {_log_msg}")

        # 添加用户消息（Claude 格式 —— 使用内容块以确保一致性）
        self.messages.append({
            "role": "user",
            "content": [
                {
                    "type": "text",
                    "text": user_message
                }
            ]
        })

        # 在 agent 循环开始前只清理一次上下文，而不是在工具执行步骤中。
        # 这确保当前运行期间创建的 tool_use/tool_result 链永远不会
        # 在执行中途被剥离（否则会导致 LLM 陷入循环）。
        self._trim_messages()

        # 清理后验证：清理可能在边界留下孤立的 tool_use
        # （例如，最后保留的轮次以 assistant tool_use 结尾，
        # 而其 tool_result 位于已丢弃的轮次中）。
        self._validate_and_fix_messages()

        self._emit_event("agent_start")

        final_response = ""
        turn = 0

        cancelled = False
        try:
            while turn < self.max_turns:
                # 在每一轮的最开始检查，这样在轮次之间到达的取消请求
                # 可以干净地短路。
                self._check_cancelled()

                turn += 1
                logger.info(f"[Agent] 第 {turn} 轮")
                self._emit_event("turn_start", {"turn": turn})

                # 调用 LLM（启用 retry_on_empty 以提高可靠性）
                assistant_msg, tool_calls = self._call_llm_stream(retry_on_empty=True)
                final_response = assistant_msg

                # 没有工具调用，结束循环
                if not tool_calls:
                    # 检查是否返回了空响应
                    if not assistant_msg:
                        logger.warning(f"[Agent] LLM 在重试后返回空响应（无内容且无工具调用）")
                        logger.info(f"[Agent] 这通常发生在 LLM 认为工具执行后任务已完成时")
                        
                        # 如果之前有工具调用，强制要求 LLM 生成文本回复
                        if turn > 1:
                            logger.info(f"[Agent] Requesting explicit response from LLM...")
                            
                            # 记住位置以便后续移除注入的提示词
                            prompt_insert_idx = len(self.messages)
                            
                            # 添加一条消息，明确要求回复用户
                            self.messages.append({
                                "role": "user",
                                "content": [{
                                    "type": "text",
                                    "text": "请向用户说明刚才工具执行的结果或回答用户的问题。"
                                }]
                            })
                            
                            # 再调用一次 LLM
                            assistant_msg, tool_calls = self._call_llm_stream(retry_on_empty=False)
                            final_response = assistant_msg
                            
                            # 从历史中移除注入的提示词，使其不会出现在持久化对话的
                            # 用户消息中。_call_llm_stream 可能在提示词之后追加了
                            # assistant 消息，因此我们只定位并移除提示词本身。
                            if (prompt_insert_idx < len(self.messages)
                                    and self.messages[prompt_insert_idx].get("role") == "user"):
                                self.messages.pop(prompt_insert_idx)
                                logger.debug("[Agent] 已从消息历史中移除注入的显式回复提示词")

                            # 如果 LLM 返回了 tool_calls 而非文本，则落入下面的
                            # 工具执行路径（不中断循环）。
                            if tool_calls:
                                logger.info(
                                    f"[Agent] LLM 在显式回复重试中返回了 tool_calls，"
                                    f"继续执行工具而非中断"
                                )
                            elif not assistant_msg:
                                # 仍然为空（无文本且无 tool_calls）：使用备选回复
                                logger.warning(f"[Agent] 显式请求后仍然为空")
                                final_response = _t(
                                    "抱歉，我暂时无法生成回复。请尝试换一种方式描述你的需求，或稍后再试。",
                                    "Sorry, I can't generate a reply right now. Please try rephrasing your request, or try again later.",
                                )
                                logger.info(f"为空的 LLM 输出生成了备选回复")
                        else:
                            # 首轮空回复，直接回退
                            final_response = _t(
                                "抱歉，我暂时无法生成回复。请尝试换一种方式描述你的需求，或稍后再试。",
                                "Sorry, I can't generate a reply right now. Please try rephrasing your request, or try again later.",
                            )
                            logger.info(f"Generated fallback response for empty LLM output")
                    else:
                        logger.info(f"💭 {assistant_msg[:150]}{'...' if len(assistant_msg) > 150 else ''}")
                    
                    # 如果显式回复重试产生了 tool_calls，跳过 break
                    # 并在同一轮迭代中继续进入工具执行分支。
                    if not tool_calls:
                        logger.debug(f"✅ Done (no tool calls)")
                        self._emit_event("turn_end", {
                            "turn": turn,
                            "has_tool_calls": False
                        })
                        break

                # 记录工具调用及参数（截断长值如 base64）
                tool_calls_str = []
                for tc in tool_calls:
                    args = tc.get('arguments') or {}
                    if isinstance(args, dict):
                        parts = []
                        for k, v in args.items():
                            v_str = str(v)
                            if len(v_str) > 200:
                                v_str = v_str[:200] + f"...（{len(v_str)} 字符）"
                            parts.append(f"{k}={v_str}")
                        args_str = ', '.join(parts)
                        if args_str:
                            tool_calls_str.append(f"{tc['name']}({args_str})")
                        else:
                            tool_calls_str.append(tc['name'])
                    else:
                        tool_calls_str.append(tc['name'])
                logger.info(f"🔧 {', '.join(tool_calls_str)}")

                # 执行工具
                tool_results = []
                tool_result_blocks = []

                try:
                    for tool_call in tool_calls:
                        # 在同一轮的工具调用之间也要检查取消
                        self._check_cancelled()
                        result = self._execute_tool(tool_call)
                        tool_results.append(result)

                        # 调试：检查工具是否在使用相同参数重复调用
                        if turn > 2:
                            # 检查最近 N 次工具调用是否存在重复
                            repeat_count = sum(
                                1 for name, ahash, _ in self.tool_failure_history[-10:]
                                if name == tool_call["name"] and ahash == self._hash_args(tool_call["arguments"])
                            )
                            if repeat_count >= 3:
                                logger.warning(
                                    f"⚠️  工具 '{tool_call['name']}' 已被相同参数调用 {repeat_count} 次。"
                                    f"这可能表示出现了循环。"
                                )

                        # 检查这是否是需要发送的文件
                        if result.get("status") == "success" and isinstance(result.get("result"), dict):
                            result_data = result.get("result")
                            if result_data.get("type") == "file_to_send":
                                self.files_to_send.append(result_data)
                                logger.info(f"📎 File queued for sending: {result_data.get('file_name', result_data.get('path'))}")
                                self._emit_event("file_to_send", result_data)
                        
                        # 检查关键错误 —— 中止整个对话
                        if result.get("status") == "critical_error":
                            logger.error(f"💥 检测到致命错误，正在中止对话")
                            final_response = result.get('result') or _t("任务执行失败", "Task execution failed")
                            return final_response

                        # 以紧凑格式记录工具结果
                        status_emoji = "✅" if result.get("status") == "success" else "❌"
                        result_data = result.get('result', '')
                        # 支持中文字符的格式化结果字符串
                        if isinstance(result_data, (dict, list)):
                            result_str = json.dumps(result_data, ensure_ascii=False)
                        else:
                            result_str = str(result_data)
                        logger.info(f"  {status_emoji} {tool_call['name']} ({result.get('execution_time', 0):.2f}s): {result_str[:200]}{'...' if len(result_str) > 200 else ''}")

                        # 构建工具结果块（Claude 格式）
                        # 以便于 LLM 理解的方式格式化内容
                        is_error = result.get("status") == "error"

                        if is_error:
                            # 对于错误，提供清晰的错误消息
                            result_content = f"Error: {result.get('result', 'Unknown error')}"
                        elif isinstance(result.get('result'), dict):
                            # 对于字典结果，使用 JSON 格式
                            result_content = json.dumps(result.get('result'), ensure_ascii=False)
                        elif isinstance(result.get('result'), str):
                            # 对于字符串结果，直接使用
                            result_content = result.get('result')
                        else:
                            # 回退到完整 JSON
                            result_content = json.dumps(result, ensure_ascii=False)

                        # 截断当前轮次过大的工具结果
                        # 历史轮次将在 _trim_messages() 中进一步截断
                        MAX_CURRENT_TURN_RESULT_CHARS = 50000
                        if len(result_content) > MAX_CURRENT_TURN_RESULT_CHARS:
                            truncated_len = len(result_content)
                            result_content = result_content[:MAX_CURRENT_TURN_RESULT_CHARS] + \
                                f"\n\n[Output truncated: {truncated_len} chars total, showing first {MAX_CURRENT_TURN_RESULT_CHARS} chars]"
                            logger.info(f"📎 Truncated tool result for '{tool_call['name']}': {truncated_len} -> {MAX_CURRENT_TURN_RESULT_CHARS} chars")

                        tool_result_block = {
                            "type": "tool_result",
                            "tool_use_id": tool_call["id"],
                            "content": result_content
                        }
                        
                        # 为 Claude API 添加 is_error 字段（帮助模型理解失败情况）
                        if is_error:
                            tool_result_block["is_error"] = True
                        
                        tool_result_blocks.append(tool_result_block)
                
                finally:
                    # 关键：始终添加 tool_result 以保持消息历史的完整性
                    # 即使工具执行失败，也必须添加错误结果以匹配 tool_use
                    if tool_result_blocks:
                        # 将工具结果作为 user 消息添加到消息历史中（Claude 格式）
                        self.messages.append({
                            "role": "user",
                            "content": tool_result_blocks
                        })

                        # 检测潜在无限循环：同一工具被成功调用多次
                        # 如果检测到，添加提示让 LLM 停止调用工具并提供回复
                        if turn >= 3 and len(tool_calls) > 0:
                            tool_name = tool_calls[0]["name"]
                            args_hash = self._hash_args(tool_calls[0]["arguments"])
                            
                            # 统计使用相同工具+参数的最近成功调用次数
                            recent_success_count = 0
                            for name, ahash, success in reversed(self.tool_failure_history[-10:]):
                                if name == tool_name and ahash == args_hash and success:
                                    recent_success_count += 1

                            # 如果相同参数的工具被成功调用 3 次以上，添加提示以停止循环
                            if recent_success_count >= 3:
                                logger.warning(
                                    f"⚠️  检测到潜在循环：'{tool_name}' 被相同参数调用了 {recent_success_count} 次。"
                                    f"正在添加提示，让 LLM 提供最终回复。"
                                )
                                # 添加温和的提示消息以引导 LLM 回复
                                self.messages.append({
                                    "role": "user",
                                    "content": [{
                                        "type": "text",
                                        "text": "工具已成功执行并返回结果。请基于这些信息向用户做出回复，不要重复调用相同的工具。"
                                    }]
                                })
                    elif tool_calls:
                        # 如果有 tool_calls 但没有 tool_result_blocks（意外错误），
                        # 为所有 tool_calls 创建错误结果以保持消息完整性
                        logger.warning("⚠️ 工具执行被中断，正在添加错误结果以保持消息历史完整")
                        emergency_blocks = []
                        for tool_call in tool_calls:
                            emergency_blocks.append({
                                "type": "tool_result",
                                "tool_use_id": tool_call["id"],
                                "content": "Error: Tool execution was interrupted",
                                "is_error": True
                            })
                        self.messages.append({
                            "role": "user",
                            "content": emergency_blocks
                        })

                self._emit_event("turn_end", {
                    "turn": turn,
                    "has_tool_calls": True,
                    "tool_count": len(tool_calls)
                })

            if turn >= self.max_turns:
                logger.warning(f"⚠️  已达到最大决策步数限制：{self.max_turns}")

                # 强制模型在不调用工具的情况下进行总结
                logger.info(f"[Agent] 在达到最大步数后请求 LLM 总结...")

                # 记住注入提示词前的位置，以便后续移除
                prompt_insert_idx = len(self.messages)

                # 添加临时提示词以强制总结
                self.messages.append({
                    "role": "user",
                    "content": [{
                        "type": "text",
                        "text": f"你已经执行了{turn}个决策步骤，达到了单次运行的最大步数限制。请总结一下你目前的执行过程和结果，告诉用户当前的进展情况。不要再调用工具，直接用文字回复。"
                    }]
                })

                # 再调用一次 LLM 以获取总结（不重试以避免循环）
                try:
                    summary_response, summary_tools = self._call_llm_stream(retry_on_empty=False)
                    if summary_response:
                        final_response = summary_response
                        logger.info(f"💭 摘要：{summary_response[:150]}{'...' if len(summary_response) > 150 else ''}")
                    else:
                        # 模型仍然不响应时的备选方案
                        final_response = _t(
                            f"我已经执行了{turn}个决策步骤，达到了单次运行的步数上限。任务可能还未完全完成，建议你将任务拆分成更小的步骤，或者换一种方式描述需求。",
                            f"I've taken {turn} decision steps and reached the per-run limit. The task may not be fully complete — try breaking it into smaller steps, or describe your request differently.",
                        )
                except Exception as e:
                    logger.warning(f"从 LLM 获取总结失败：{e}")
                    final_response = _t(
                        f"我已经执行了{turn}个决策步骤，达到了单次运行的步数上限。任务可能还未完全完成，建议你将任务拆分成更小的步骤，或者换一种方式描述需求。",
                        f"I've taken {turn} decision steps and reached the per-run limit. The task may not be fully complete — try breaking it into smaller steps, or describe your request differently.",
                    )
                finally:
                    # 从历史中移除注入的用户提示词，以避免污染持久化对话记录。
                    # assistant 的总结（如果有）已由 _call_llm_stream 追加并保留。
                    if (prompt_insert_idx < len(self.messages)
                            and self.messages[prompt_insert_idx].get("role") == "user"):
                        self.messages.pop(prompt_insert_idx)
                        logger.debug("[Agent] 已从消息历史中移除注入的最大步数提示词")

        except AgentCancelledError:
            # 用户发起停止：干净地清理消息历史，使下一轮不受影响；
            # 渠道会发送"已取消"的 UI 事件。
            cancelled = True
            logger.info(f"[Agent] 🛑 已被用户取消（第 {turn} 轮）")
            self._handle_cancelled(final_response)
            if not final_response or not final_response.strip():
                final_response = "_(已取消)_"

        except Exception as e:
            logger.error(f"❌ Agent 执行错误：{e}")
            self._emit_event("error", {"error": str(e)})
            raise

        finally:
            final_response = final_response.strip() if final_response else final_response
            if cancelled:
                # 在 agent_end 之前发送，以便渠道可以将 UI 标记为已取消
                self._emit_event("agent_cancelled", {"final_response": final_response})
            logger.info(f"[Agent] 🏁 完成（{turn} 轮）" + (" [已取消]" if cancelled else ""))
            self._emit_event("agent_end", {"final_response": final_response, "cancelled": cancelled})

        return final_response

    def _call_llm_stream(self, retry_on_empty=True, retry_count=0, max_retries=3,
                         _overflow_retry: bool = False) -> Tuple[str, List[Dict]]:
        """
        以流式方式调用 LLM，并在出错时自动重试

        参数：
            retry_on_empty: 收到空响应时是否重试一次
            retry_count: 当前重试次数（内部使用）
            max_retries: API 错误的最大重试次数
            _overflow_retry: 内部标志，表示这是上下文溢出后的重试

        返回：
            (response_text, tool_calls)
        """
        # 验证并修复消息历史（例如孤立的 tool_result 块）。
        # 上下文修剪在 run_stream() 中循环开始前只执行一次，
        # 而不是在这里 —— 在执行中途修剪会剥离当前运行的
        # tool_use/tool_result 链，导致 LLM 循环。
        self._validate_and_fix_messages()

        # 准备消息
        messages = self._prepare_messages()
        turns = self._identify_complete_turns()
        logger.info(f"向 LLM 发送 {len(messages)} 条消息（{len(turns)} 轮）")

        # 拉入本轮开始后已完成加载的任何 MCP 工具。
        # 廉价的字典合并（微秒级）—— 允许 agent 在对话中途
        # 获取新可用的 MCP 工具，无需重启会话。
        try:
            from tools import ToolManager
            ToolManager().sync_mcp_into_agent(self)
        except Exception as e:
            logger.debug(f"[Agent] MCP 同步跳过：{e}")

        # 准备工具定义。优先使用 get_json_schema()（允许工具在运行时
        # 扩充 schema），否则回退到静态的 `tool.params`（MCP 工具依赖于此）。
        tools_schema = None
        if self.tools:
            tools_schema = []
            for tool in self.tools.values():
                input_schema = tool.params
                try:
                    dynamic = (tool.get_json_schema() or {}).get("parameters") or {}
                    if dynamic.get("properties"):
                        input_schema = dynamic
                except Exception:
                    pass
                tools_schema.append({
                    "name": tool.name,
                    "description": tool.description,
                    "input_schema": input_schema,
                })

        # 调试：转储发送给 LLM 的完整系统提示词和消息。
        # 由 `debug` 配置控制，避免淹没正常日志。
        # try:
        #     from config import conf
        #     if conf().get("debug", False):
        #         logger.debug(
        #             "[Agent][debug] 发送给 LLM 的系统提示词 "
        #             f"（{len(self.system_prompt or '')} 字符）：\n"
        #             "================ 系统提示词开始 ================\n"
        #             f"{self.system_prompt}\n"
        #             "================ 系统提示词结束 =================="
        #         )
        #         logger.info(f"[Agent][debug] 发送给 LLM 的消息：{messages}")
        # except Exception:
        #     pass

        # 创建请求
        request = LLMRequest(
            messages=messages,
            temperature=0,
            stream=True,
            tools=tools_schema,
            system=self.system_prompt  # 为 Claude API 单独传递系统提示词
        )

        self._emit_event("message_start", {"role": "assistant"})

        # 流式响应
        full_content = ""
        full_reasoning = ""
        tool_calls_buffer = {}  # {index: {id, name, arguments}}
        gemini_raw_parts = None  # 保留 Gemini thoughtSignature 以支持往返
        stop_reason = None  # 追踪流停止的原因

        try:
            stream = self.model.call_stream(request)

            # 每 N 个数据块探测一次取消，以限制响应时间，
            # 而无需在每个 token 上都检查。
            _cancel_probe_counter = 0
            _CANCEL_PROBE_EVERY = 8

            for chunk in stream:
                _cancel_probe_counter += 1
                if _cancel_probe_counter >= _CANCEL_PROBE_EVERY:
                    _cancel_probe_counter = 0
                    if self.cancel_event is not None and self.cancel_event.is_set():
                        # 仅持久化部分文本；tool_use 参数可能在流传输中途
                        # 被截断，导致验证失败。
                        logger.info("[Agent] 在流式传输中检测到取消，正在中止 LLM 调用")
                        if full_content:
                            partial_msg = {
                                "role": "assistant",
                                "content": [{"type": "text", "text": full_content}],
                            }
                            self.messages.append(partial_msg)
                        self._emit_event("message_end", {
                            "content": full_content,
                            "tool_calls": [],
                            "cancelled": True,
                        })
                        raise AgentCancelledError("在 LLM 流式传输期间取消")

                # 检查错误
                if isinstance(chunk, dict) and chunk.get("error"):
                    # 从嵌套结构中提取错误消息
                    error_data = chunk.get("error", {})
                    if isinstance(error_data, dict):
                        error_msg = error_data.get("message", chunk.get("message", "未知错误"))
                        error_code = error_data.get("code", "")
                        error_type = error_data.get("type", "")
                    else:
                        error_msg = chunk.get("message", str(error_data))
                        error_code = ""
                        error_type = ""

                    status_code = chunk.get("status_code", "N/A")

                    # 记录包含所有可用信息的错误
                    logger.error(f"   Message: {error_msg}")
                    logger.error(f"   Status Code: {status_code}")
                    logger.error(f"   Error Code: {error_code}")
                    logger.error(f"   Error Type: {error_type}")
                    logger.error(f"   Full chunk: {chunk}")
                    
                    # 检查是否为上下文溢出错误（基于关键词，适用于所有模型）
                    # 不依赖特定状态码，因为不同提供者使用不同的状态码
                    error_msg_lower = error_msg.lower()
                    is_overflow = any(keyword in error_msg_lower for keyword in [
                        'context length exceeded', 'maximum context length', 'prompt is too long',
                        'context overflow', 'context window', 'too large', 'exceeds model context',
                        'request_too_large', 'request exceeds the maximum size', 'tokens exceed'
                    ])

                    if is_overflow:
                        # 标记为上下文溢出以进行特殊处理
                        raise Exception(f"[CONTEXT_OVERFLOW] {error_msg}（状态码：{status_code}）")
                    else:
                        # 抛出包含完整错误信息的异常以用于重试逻辑
                        raise Exception(f"{error_msg}（状态码：{status_code}，错误码：{error_code}，类型：{error_type}）")

                # 解析数据块
                if isinstance(chunk, dict) and chunk.get("choices"):
                    choice = chunk["choices"][0]
                    delta = choice.get("delta", {})

                    # 捕获 finish_reason（如果存在）
                    finish_reason = choice.get("finish_reason")
                    if finish_reason:
                        stop_reason = finish_reason

                    reasoning_delta = delta.get("reasoning_content") or ""
                    if reasoning_delta:
                        full_reasoning += reasoning_delta
                        if self._is_thinking_enabled():
                            self._emit_event("reasoning_update", {"delta": reasoning_delta})

                    # 处理文本内容
                    content_delta = delta.get("content") or ""
                    if content_delta:
                        # 从内容中过滤掉 <think> 标签
                        filtered_delta = self._filter_think_tags(content_delta)
                        full_content += filtered_delta
                        if filtered_delta:  # 仅在过滤后仍有内容时发送事件
                            self._emit_event("message_update", {"delta": filtered_delta})

                    # 处理工具调用
                    if "tool_calls" in delta and delta["tool_calls"]:
                        for tc_delta in delta["tool_calls"]:
                            index = tc_delta.get("index", 0)

                            if index not in tool_calls_buffer:
                                tool_calls_buffer[index] = {
                                    "id": "",
                                    "name": "",
                                    "arguments": ""
                                }

                            if tc_delta.get("id"):
                                tool_calls_buffer[index]["id"] = tc_delta["id"]

                            if "function" in tc_delta:
                                func = tc_delta["function"]
                                if func.get("name"):
                                    tool_calls_buffer[index]["name"] = func["name"]
                                if func.get("arguments"):
                                    tool_calls_buffer[index]["arguments"] += func["arguments"]

                    # 保留 _gemini_raw_parts 以支持 Gemini thoughtSignature 往返
                    # （直接 Gemini：parts 列表；LinkAI 代理：JSON parts 的 base64 字符串）
                    if "_gemini_raw_parts" in delta:
                        gemini_raw_parts = delta["_gemini_raw_parts"]
                    elif isinstance(choice, dict) and choice.get("_gemini_raw_parts"):
                        gemini_raw_parts = choice["_gemini_raw_parts"]

        except AgentCancelledError:
            # 必须原样传播；绝不能将其视为可重试的错误。
            raise

        except Exception as e:
            error_str = str(e)
            error_str_lower = error_str.lower()

            # 检查是否为上下文溢出错误（不可重试，需要重置会话）
            # 方法 1：检查特殊标记（在上述流式错误处理中设置）
            is_context_overflow = '[context_overflow]' in error_str_lower

            # 方法 2：对非流式错误回退到关键词匹配
            if not is_context_overflow:
                is_context_overflow = any(keyword in error_str_lower for keyword in [
                    'context length exceeded', 'maximum context length', 'prompt is too long',
                    'context overflow', 'context window', 'too large', 'exceeds model context',
                    'request_too_large', 'request exceeds the maximum size'
                ])

            # 检查是否为消息格式错误（不完整的 tool_use/tool_result 配对）
            # 这种情况发生在之前的对话有工具失败或上下文修剪
            # 破坏了 tool_use/tool_result 配对时。
            # 注意：MiniMax 对于 tool_call_id 不匹配返回错误 2013
            # "tool result's tool id(...) not found" —— 以下关键词故意范围较宽，以涵盖
            # 标准（Claude/OpenAI）和特定于提供者（MiniMax）的变体。
            is_message_format_error = any(keyword in error_str_lower for keyword in [
                'tool_use', 'tool_result', 'tool result', 'without', 'immediately after',
                'corresponding', 'must have', 'each',
                'tool_call_id', 'tool id', 'is not found', 'not found', 'tool_calls',
                'must be a response to a preceeding message',
                '2013',  # MiniMax 的 tool_call_id 不匹配错误码
            ]) and ('400' in error_str_lower or 'status: 400' in error_str_lower
                     or 'invalid_request' in error_str_lower
                     or 'invalidparameter' in error_str_lower)
            
            if is_context_overflow or is_message_format_error:
                error_type = "上下文溢出" if is_context_overflow else "消息格式错误"
                logger.error(f"💥 检测到 {error_type}：{e}")

                # 在修剪前刷新内存以保留即将丢失的上下文
                if is_context_overflow and self.agent.memory_manager:
                    user_id = getattr(self.agent, '_current_user_id', None)
                    self.agent.memory_manager.flush_memory(
                        messages=self.messages, user_id=user_id,
                        reason="overflow", max_messages=0
                    )

                # 策略：先尝试激进修剪，仅将清空作为最后手段
                if is_context_overflow and not _overflow_retry:
                    trimmed = self._aggressive_trim_for_overflow()
                    if trimmed:
                        logger.warning("🔄 已激进修剪上下文，正在重试...")
                        return self._call_llm_stream(
                            retry_on_empty=retry_on_empty,
                            retry_count=retry_count,
                            max_retries=max_retries,
                            _overflow_retry=True
                        )

                # 激进修剪无效，或者这是消息格式错误
                # -> 清空所有内容并清理数据库以防止重新加载脏数据
                logger.warning("🔄 正在清空对话历史以恢复")
                self.messages.clear()
                self._clear_session_db()
                if is_context_overflow:
                    raise Exception(_t(
                        "抱歉，对话历史过长导致上下文溢出。我已清空历史记录，请重新描述你的需求。",
                        "Sorry, the conversation history got too long and overflowed the context. I've cleared the history — please describe your request again.",
                    ))
                else:
                    raise Exception(_t(
                        "抱歉，之前的对话出现了问题。我已清空历史记录，请重新发送你的消息。",
                        "Sorry, something went wrong with the earlier conversation. I've cleared the history — please send your message again.",
                    ))
            
            # 检查是否为速率限制错误（429）
            is_rate_limit = '429' in error_str_lower or 'rate limit' in error_str_lower

            # 检查错误是否可重试（超时、连接、服务器繁忙等）
            is_retryable = any(keyword in error_str_lower for keyword in [
                'timeout', 'timed out', 'connection', 'network',
                'rate limit', 'overloaded', 'unavailable', 'busy', 'retry',
                '429', '500', '502', '503', '504', '512'
            ])

            if is_retryable and retry_count < max_retries:
                # 速率限制需要更长的等待时间
                if is_rate_limit:
                    wait_time = 30 + (retry_count * 15)  # 速率限制：30 秒、45 秒、60 秒
                else:
                    wait_time = (retry_count + 1) * 2  # 其他错误：2 秒、4 秒、6 秒

                logger.warning(f"⚠️ LLM API 错误（第 {retry_count + 1}/{max_retries} 次尝试）：{e}")
                logger.info(f"将在 {wait_time} 秒后重试...")
                time.sleep(wait_time)
                return self._call_llm_stream(
                    retry_on_empty=retry_on_empty, 
                    retry_count=retry_count + 1,
                    max_retries=max_retries
                )
            else:
                if retry_count >= max_retries:
                    logger.error(f"❌ LLM API 错误，已重试 {max_retries} 次：{e}", exc_info=True)
                else:
                    logger.error(f"❌ LLM 调用错误（不可重试）：{e}", exc_info=True)
                raise

        # 解析工具调用
        tool_calls = []
        for idx in sorted(tool_calls_buffer.keys()):
            tc = tool_calls_buffer[idx]

            # 确保工具有效的 ID（某些提供者返回空/None ID）
            tool_id = tc.get("id") or ""
            if not tool_id:
                import uuid
                tool_id = f"call_{uuid.uuid4().hex[:24]}"

            args_str = tc.get("arguments") or ""
            arguments, parse_err = _parse_tool_args(args_str, stop_reason)
            if parse_err:
                logger.error(
                    f"工具参数解析失败：{tc['name']}（{len(args_str)} 字符）：{parse_err}"
                )
                tool_calls.append({
                    "id": tool_id,
                    "name": tc["name"],
                    "arguments": {},
                    "_parse_error": parse_err,
                })
                continue

            tool_calls.append({
                "id": tool_id,
                "name": tc["name"],
                "arguments": arguments
            })

        # 检查空响应，如果启用则重试一次
        if retry_on_empty and not full_content and not tool_calls:
            logger.warning(f"⚠️  LLM 返回空响应（stop_reason: {stop_reason}），正在重试一次...")
            self._emit_event("message_end", {
                "content": "",
                "tool_calls": [],
                "empty_retry": True,
                "stop_reason": stop_reason
            })
            # 不带重试标志重试以避免无限循环
            return self._call_llm_stream(
                retry_on_empty=False,
                retry_count=retry_count,
                max_retries=max_retries
            )

        # 再次过滤 full_content（以防标签在数据块间被分割）
        full_content = self._filter_think_tags(full_content)

        # 将 assistant 消息添加到历史中（Claude 格式使用内容块）
        assistant_msg = {"role": "assistant", "content": []}

        if full_reasoning:
            stored_reasoning = _truncate_reasoning_for_storage(full_reasoning)
            if len(stored_reasoning) < len(full_reasoning):
                logger.info(
                    f"[推理内容] 已截断用于存储："
                    f"{len(full_reasoning)} -> {len(stored_reasoning)} 字符"
                )
            assistant_msg["content"].append({
                "type": "thinking",
                "thinking": stored_reasoning
            })

        if full_content:
            assistant_msg["content"].append({
                "type": "text",
                "text": full_content
            })

        # 如果存在 tool_use 块则添加
        if tool_calls:
            for tc in tool_calls:
                assistant_msg["content"].append({
                    "type": "tool_use",
                    "id": tc.get("id", ""),
                    "name": tc.get("name", ""),
                    "input": tc.get("arguments", {})
                })
        
        if gemini_raw_parts:
            assistant_msg["_gemini_raw_parts"] = gemini_raw_parts

        # 仅在内容非空时追加
        if assistant_msg["content"]:
            self.messages.append(assistant_msg)

        self._emit_event("message_end", {
            "content": full_content,
            "tool_calls": tool_calls
        })

        return full_content, tool_calls

    def _execute_tool(self, tool_call: Dict) -> Dict[str, Any]:
        """
        执行工具

        参数：
            tool_call: {"id": str, "name": str, "arguments": dict}

        返回：
            工具执行结果
        """
        tool_name = tool_call["name"]
        tool_id = tool_call["id"]
        arguments = tool_call["arguments"]

        if "_parse_error" in tool_call:
            result = {
                "status": "error",
                "result": tool_call["_parse_error"],
                "execution_time": 0,
            }
            self._record_tool_result(tool_name, arguments, False)
            return result

        # 检查连续失败（重试保护）
        should_stop, stop_reason, is_critical = self._check_consecutive_failures(tool_name, arguments)
        if should_stop:
            logger.error(f"🛑 {stop_reason}")
            self._record_tool_result(tool_name, arguments, False)

            if is_critical:
                # 关键失败 —— 中止整个对话
                result = {
                    "status": "critical_error",
                    "result": stop_reason,
                    "execution_time": 0
                }
            else:
                # 普通失败 —— 让 LLM 尝试不同方法
                result = {
                    "status": "error",
                    "result": f"{stop_reason}\n\n当前方法行不通，请尝试完全不同的方法或向用户询问更多信息。",
                    "execution_time": 0
                }
            return result

        self._emit_event("tool_execution_start", {
            "tool_call_id": tool_id,
            "tool_name": tool_name,
            "arguments": arguments
        })

        try:
            tool = self.tools.get(tool_name)
            if not tool:
                raise ValueError(self._build_tool_not_found_message(tool_name))

            # 设置工具上下文
            tool.model = self.model
            tool.context = self.agent
            tool.progress_callback = lambda message: self._emit_event(
                "tool_execution_progress",
                {
                    "tool_call_id": tool_id,
                    "tool_name": tool_name,
                    "message": message,
                }
            )

            # 执行工具
            start_time = time.time()
            try:
                result: ToolResult = tool.execute_tool(arguments)
            finally:
                tool.progress_callback = None
            execution_time = time.time() - start_time

            result_dict = {
                "status": result.status,
                "result": result.result,
                "execution_time": execution_time
            }

            # 记录工具结果以用于失败追踪
            success = result.status == "success"
            self._record_tool_result(tool_name, arguments, success)

            # 技能创建后自动刷新技能
            if tool_name == "bash" and result.status == "success":
                command = arguments.get("command", "")
                if "init_skill.py" in command and self.agent.skill_manager:
                    logger.info("检测到技能创建，正在刷新技能列表...")
                    self.agent.refresh_skills()
                    logger.info(f"技能已刷新！现在有 {len(self.agent.skill_manager.skills)} 个技能")

            self._emit_event("tool_execution_end", {
                "tool_call_id": tool_id,
                "tool_name": tool_name,
                **result_dict
            })

            return result_dict

        except Exception as e:
            logger.error(f"工具执行错误：{e}")
            error_result = {
                "status": "error",
                "result": str(e),
                "execution_time": 0
            }
            # 记录失败
            self._record_tool_result(tool_name, arguments, False)
            
            self._emit_event("tool_execution_end", {
                "tool_call_id": tool_id,
                "tool_name": tool_name,
                **error_result
            })
            return error_result

    def _build_tool_not_found_message(self, tool_name: str) -> str:
        """当工具未找到时构建有帮助的错误消息。

        如果 skill_manager 中存在同名技能，读取其 SKILL.md
        并将内容包含在内，以便 LLM 知道如何使用它。
        """
        available_tools = list(self.tools.keys())
        base_msg = f"Tool '{tool_name}' not found. Available tools: {available_tools}"

        skill_manager = getattr(self.agent, 'skill_manager', None)
        if not skill_manager:
            return base_msg

        skill_entry = skill_manager.get_skill(tool_name)
        if not skill_entry:
            return base_msg

        skill = skill_entry.skill
        skill_md_path = skill.file_path
        skill_content = ""
        try:
            with open(skill_md_path, 'r', encoding='utf-8') as f:
                skill_content = f.read()
        except Exception:
            skill_content = skill.description

        logger.info(
            f"[Agent] 工具 '{tool_name}' 未找到，但匹配到了技能 '{skill.name}'。"
            f"正在引导 LLM 使用该技能。"
        )

        return (
            f"Tool '{tool_name}' is not a built-in tool, but a matching skill "
            f"'{skill.name}' is available. You should use existing tools (e.g. bash with curl) "
            f"to accomplish this task following the skill instructions below:\n\n"
            f"--- SKILL: {skill.name} (path: {skill_md_path}) ---\n"
            f"{skill_content}\n"
            f"--- END SKILL ---\n\n"
            f"Available tools: {available_tools}"
        )

    def _validate_and_fix_messages(self):
        """委托给共享的清理器（参见 message_sanitizer.py）。"""
        sanitize_claude_messages(self.messages)

    def _identify_complete_turns(self) -> List[Dict]:
        """
        识别完整的对话轮次
        
        一个完整轮次包括：
        1. 用户消息（text）
        2. AI 回复（可能包含 tool_use）
        3. 工具结果（tool_result，如果有）
        4. 后续 AI 回复（如果有）
        
        Returns:
            List of turns, each turn is a dict with 'messages' list
        """
        turns = []
        current_turn = {'messages': []}
        
        for msg in self.messages:
            role = msg.get('role')
            content = msg.get('content', [])
            
            if role == 'user':
                # 判断是否为真实的用户查询（而非 tool_result 注入
                # 或 agent 循环注入的内部提示消息）。
                is_user_query = False
                has_tool_result = False
                if isinstance(content, list):
                    has_text = any(
                        isinstance(block, dict) and block.get('type') == 'text'
                        for block in content
                    )
                    has_tool_result = any(
                        isinstance(block, dict) and block.get('type') == 'tool_result'
                        for block in content
                    )
                    # 包含 tool_result 的消息始终是内部消息，
                    # 即使它也包含文本块（不应发生，但为安全起见）。
                    is_user_query = has_text and not has_tool_result
                elif isinstance(content, str):
                    is_user_query = True
                
                if is_user_query:
                    if current_turn['messages']:
                        turns.append(current_turn)
                    current_turn = {'messages': [msg]}
                else:
                    current_turn['messages'].append(msg)
            else:
                # AI 回复，属于当前轮次
                current_turn['messages'].append(msg)
        
        # 添加最后一个轮次
        if current_turn['messages']:
            turns.append(current_turn)
        
        return turns
    
    def _estimate_turn_tokens(self, turn: Dict) -> int:
        """估算一个轮次的 tokens"""
        return sum(
            self.agent._estimate_message_tokens(msg) 
            for msg in turn['messages']
        )

    def _truncate_historical_tool_results(self):
        """
        截断历史消息中的 tool_result 内容以减少上下文大小。

        当前轮次结果保留 30K 字符（在创建时截断）。
        历史轮次结果在此进一步截断至 10K 字符。
        在基于 token 的修剪之前运行，这样我们先缩小过大的结果，
        可能避免删除整个轮次的需要。
        """
        MAX_HISTORY_RESULT_CHARS = 20000

        if len(self.messages) < 2:
            return

        # 找到最后一条用户文本消息的起始位置（= 当前轮次边界）
        # 跳过当前轮次的消息以保留其完整内容
        current_turn_start = len(self.messages)
        for i in range(len(self.messages) - 1, -1, -1):
            msg = self.messages[i]
            if msg.get("role") == "user":
                content = msg.get("content", [])
                if isinstance(content, list) and any(
                    isinstance(b, dict) and b.get("type") == "text" for b in content
                ):
                    current_turn_start = i
                    break
                elif isinstance(content, str):
                    current_turn_start = i
                    break

        truncated_count = 0
        for i in range(current_turn_start):
            msg = self.messages[i]
            if msg.get("role") != "user":
                continue
            content = msg.get("content", [])
            if not isinstance(content, list):
                continue

            for block in content:
                if not isinstance(block, dict) or block.get("type") != "tool_result":
                    continue
                result_str = block.get("content", "")
                if isinstance(result_str, str) and len(result_str) > MAX_HISTORY_RESULT_CHARS:
                    original_len = len(result_str)
                    block["content"] = result_str[:MAX_HISTORY_RESULT_CHARS] + \
                        f"\n\n[Historical output truncated: {original_len} -> {MAX_HISTORY_RESULT_CHARS} chars]"
                    truncated_count += 1

        if truncated_count > 0:
            logger.info(f"📎 Truncated {truncated_count} historical tool result(s) to {MAX_HISTORY_RESULT_CHARS} chars")

    def _aggressive_trim_for_overflow(self) -> bool:
        """
        当 API 返回真正的溢出错误时，激进地修剪上下文。

        此方法比普通的 _trim_messages 更进一步：
        1. 将所有工具结果（包括当前轮次）截断到较小的限制
        2. 仅保留最后 5 个完整的对话轮次
        3. 截断过长的用户消息

        返回：
            消息已被修剪时返回 True（值得重试），没有可修剪的内容时返回 False
        """
        if not self.messages:
            return False

        original_count = len(self.messages)

        # 步骤 1：激进地将所有工具结果截断至 5K 字符
        AGGRESSIVE_LIMIT = 10000
        truncated = 0
        for msg in self.messages:
            content = msg.get("content", [])
            if not isinstance(content, list):
                continue
            for block in content:
                if not isinstance(block, dict):
                    continue
                # 截断 tool_result 块
                if block.get("type") == "tool_result":
                    result_str = block.get("content", "")
                    if isinstance(result_str, str) and len(result_str) > AGGRESSIVE_LIMIT:
                        block["content"] = (
                            result_str[:AGGRESSIVE_LIMIT]
                            + f"\n\n[已截断用于上下文恢复："
                            f"{len(result_str)} -> {AGGRESSIVE_LIMIT} 字符]"
                        )
                        truncated += 1
                # 截断 tool_use 输入块（例如大量的写入内容）
                if block.get("type") == "tool_use" and isinstance(block.get("input"), dict):
                    input_str = json.dumps(block["input"], ensure_ascii=False)
                    if len(input_str) > AGGRESSIVE_LIMIT:
                        # 仅保留输入的摘要
                        for key, val in block["input"].items():
                            if isinstance(val, str) and len(val) > 1000:
                                block["input"][key] = (
                                    val[:1000]
                                    + f"... [已截断 {len(val)} 字符]"
                                )
                        truncated += 1

        # 步骤 2：截断过长的用户文本消息（例如粘贴的内容）
        USER_MSG_LIMIT = 10000
        for msg in self.messages:
            if msg.get("role") != "user":
                continue
            content = msg.get("content", [])
            if isinstance(content, list):
                for block in content:
                    if isinstance(block, dict) and block.get("type") == "text":
                        text = block.get("text", "")
                        if len(text) > USER_MSG_LIMIT:
                            block["text"] = (
                                text[:USER_MSG_LIMIT]
                                + f"\n\n[Message truncated for context recovery: "
                                f"{len(text)} -> {USER_MSG_LIMIT} chars]"
                            )
                            truncated += 1
            elif isinstance(content, str) and len(content) > USER_MSG_LIMIT:
                msg["content"] = (
                    content[:USER_MSG_LIMIT]
                    + f"\n\n[Message truncated for context recovery: "
                    f"{len(content)} -> {USER_MSG_LIMIT} chars]"
                )
                truncated += 1

        # 步骤 3：仅保留最后 5 个完整轮次
        turns = self._identify_complete_turns()
        if len(turns) > 5:
            kept_turns = turns[-5:]
            new_messages = []
            for turn in kept_turns:
                new_messages.extend(turn["messages"])
            removed = len(turns) - 5
            self.messages[:] = new_messages
            logger.info(
                f"🔧 Aggressive trim: removed {removed} old turns, "
                f"truncated {truncated} large blocks, "
                f"{original_count} -> {len(self.messages)} messages"
            )
            return True

        if truncated > 0:
            logger.info(
                f"🔧 Aggressive trim: truncated {truncated} large blocks "
                f"(no turns removed, only {len(turns)} turn(s) left)"
            )
            return True

        # 没有剩余内容可修剪
        logger.warning("🔧 Aggressive trim: nothing to trim, will clear history")
        return False

    def _build_context_summary_callback(self, discarded_turns: list, kept_turns: list):
        """
        构建一个回调，将 LLM 摘要注入到 *kept_turns* 的第一条用户消息中。
        如果没有有效的注入目标则返回 None。

        该回调被传递给 flush_from_messages，以便写入日常记忆的
        同一个 LLM 调用也提供上下文内摘要。
        """
        if not kept_turns:
            return None

        # 在 kept_turns 中找到第一条用户文本块作为注入目标
        target_block = None
        for turn in kept_turns:
            for msg in turn["messages"]:
                if msg.get("role") == "user":
                    content = msg.get("content", [])
                    if isinstance(content, list):
                        for block in content:
                            if isinstance(block, dict) and block.get("type") == "text":
                                target_block = block
                                break
                    if target_block:
                        break
            if target_block:
                break

        if not target_block:
            return None

        turn_count = len(discarded_turns)
        original_text = target_block["text"]

        def _on_summary_ready(summary: str):
            if not summary or not summary.strip():
                return
            target_block["text"] = (
                f"[系统：先前对话摘要 —— "
                f"{turn_count} 轮已被压缩]\n\n"
                f"{summary.strip()}\n\n"
                f"最近的对话在下方继续。\n\n---\n\n"
                f"{original_text}"
            )
            logger.info(
                f"📝 上下文摘要已注入 "
                f"（{len(summary)} 字符，{turn_count} 轮）"
            )

        return _on_summary_ready

    def _trim_messages(self):
        """
        智能清理消息历史，保持对话完整性

        使用完整轮次作为清理单位，确保：
        1. 不会在对话中间截断
        2. 工具调用链（tool_use + tool_result）保持完整
        3. 每轮对话都是完整的（用户消息 + AI回复 + 工具调用）
        """
        if not self.messages or not self.agent:
            return

        # 步骤 0：截断历史轮次中的大工具结果（30K -> 10K）
        self._truncate_historical_tool_results()

        # Step 1: 识别完整轮次
        turns = self._identify_complete_turns()
        
        if not turns:
            return
        
        # Step 2: 轮次限制 - 超出时移除前一半，保留后一半
        if len(turns) > self.max_context_turns:
            removed_count = len(turns) // 2
            keep_count = len(turns) - removed_count
            
            discarded_turns = turns[:removed_count]
            turns = turns[-keep_count:]

            logger.info(
                f"💾 上下文轮次超出：{keep_count + removed_count} > {self.max_context_turns}，"
                f"已修剪至 {keep_count} 轮（移除了 {removed_count} 轮）"
            )

            # 刷新到日常记忆 + 注入上下文摘要（单次异步 LLM 调用）
            if self.agent.memory_manager:
                discarded_messages = []
                for turn in discarded_turns:
                    discarded_messages.extend(turn["messages"])
                if discarded_messages:
                    user_id = getattr(self.agent, '_current_user_id', None)
                    cb = self._build_context_summary_callback(discarded_turns, turns)
                    self.agent.memory_manager.flush_memory(
                        messages=discarded_messages, user_id=user_id,
                        reason="trim", max_messages=0,
                        context_summary_callback=cb,
                    )

        # 步骤 3：Token 限制 - 保留完整轮次
        # 从 agent 获取上下文窗口（基于模型）
        context_window = self.agent._get_model_context_window()

        # 如果配置了 max_context_tokens 则使用
        if hasattr(self.agent, 'max_context_tokens') and self.agent.max_context_tokens:
            max_tokens = self.agent.max_context_tokens
        else:
            # 为响应生成保留 10%
            reserve_tokens = int(context_window * 0.1)
            max_tokens = context_window - reserve_tokens

        # 估算系统提示词的 token 数
        system_tokens = self.agent._estimate_message_tokens({"role": "system", "content": self.system_prompt})
        available_tokens = max_tokens - system_tokens

        # 计算当前 token 数
        current_tokens = sum(self._estimate_turn_tokens(turn) for turn in turns)

        # 如果在限制内，重建消息列表并返回
        if current_tokens + system_tokens <= max_tokens:
            # 从轮次重建消息列表
            new_messages = []
            for turn in turns:
                new_messages.extend(turn['messages'])

            old_count = len(self.messages)
            self.messages = new_messages

            # 记录是否因轮次限制而移除了消息
            if old_count > len(self.messages):
                logger.info(f"   已重建消息列表：{old_count} -> {len(self.messages)} 条消息")
            return

        # Token 限制超出 —— 基于轮次数量的分层策略：
        #
        #   轮次少（<5）：将所有轮次压缩为纯文本（剥离工具链，
        #                 保留用户查询 + 最终回复）。绝不丢弃轮次
        #                 —— 当上下文单薄时，丢失哪怕一轮都太可惜。
        #
        #   轮次多（>=5）：直接丢弃前一半轮次。
        #                  当轮次足够多时，最旧的轮次不那么关键，
        #                  保留最近的一半完整轮次（含完整工具链）更有用。

        COMPRESS_THRESHOLD = 5

        if len(turns) < COMPRESS_THRESHOLD:
            # --- 轮次少：将所有轮次压缩为纯文本，绝不丢弃 ---
            compressed_turns = []
            for t in turns:
                compressed = compress_turn_to_text_only(t)
                if compressed["messages"]:
                    compressed_turns.append(compressed)

            new_messages = []
            for turn in compressed_turns:
                new_messages.extend(turn["messages"])

            new_tokens = sum(self._estimate_turn_tokens(t) for t in compressed_turns)
            old_count = len(self.messages)
            self.messages = new_messages

            logger.info(
                f"📦 上下文 token 超出（轮次<{COMPRESS_THRESHOLD}）："
                f"~{current_tokens + system_tokens} > {max_tokens}，"
                f"已将全部 {len(turns)} 轮压缩为纯文本 "
                f"（{old_count} -> {len(self.messages)} 条消息，"
                f"~{current_tokens + system_tokens} -> ~{new_tokens + system_tokens} token）"
            )
            return

        # --- 轮次多（>=5）：丢弃较旧的一半，保留较新的一半 ---
        removed_count = len(turns) // 2
        keep_count = len(turns) - removed_count
        discarded_turns = turns[:removed_count]
        kept_turns = turns[-keep_count:]
        kept_tokens = sum(self._estimate_turn_tokens(t) for t in kept_turns)

        logger.info(
            f"🔄 上下文 token 超出：~{current_tokens + system_tokens} > {max_tokens}，"
            f"已修剪至 {keep_count} 轮（移除了 {removed_count} 轮）"
        )

        if self.agent.memory_manager:
            discarded_messages = []
            for turn in discarded_turns:
                discarded_messages.extend(turn["messages"])
            if discarded_messages:
                user_id = getattr(self.agent, '_current_user_id', None)
                cb = self._build_context_summary_callback(discarded_turns, kept_turns)
                self.agent.memory_manager.flush_memory(
                    messages=discarded_messages, user_id=user_id,
                    reason="trim", max_messages=0,
                    context_summary_callback=cb,
                )

        new_messages = []
        for turn in kept_turns:
            new_messages.extend(turn['messages'])

        old_count = len(self.messages)
        self.messages = new_messages

        logger.info(
            f"   已移除 {removed_count} 轮 "
            f"（{old_count} -> {len(self.messages)} 条消息，"
            f"~{current_tokens + system_tokens} -> ~{kept_tokens + system_tokens} token）"
        )

    def _clear_session_db(self):
        """
        从 SQLite 数据库中清除当前会话持久化的消息。

        这可以防止脏数据（损坏的 tool_use/tool_result 配对）在
        下一次请求或重启后被重新加载。
        """
        try:
            session_id = getattr(self.agent, '_current_session_id', None)
            if not session_id:
                return
            from agent.memory import get_conversation_store
            store = get_conversation_store()
            store.clear_session(session_id)
            logger.info(f"🗑️ Cleared dirty session data from DB: {session_id}")
        except Exception as e:
            logger.warning(f"Failed to clear session DB: {e}")

    def _prepare_messages(self) -> List[Dict[str, Any]]:
        """
        准备要发送给 LLM 的消息

        注意：对于 Claude API，系统提示词应通过 system 参数单独传递，
        而不是作为消息。AgentLLMModel 会处理这一点。
        """
        # 不在此处添加系统消息 —— 将由 LLM 适配器单独处理
        return self.messages
