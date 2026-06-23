import json
import os
import time
import threading

from common.log import logger
from core.models import LLMRequest, LLMModel
from core.agent_stream import AgentStreamExecutor
from core.result import AgentAction, AgentActionType, ToolResult, AgentResult
from skills.manager import SkillManager
from tools.base_tool import BaseTool, ToolStage


class Agent:
    def __init__(self, system_prompt: str, description: str = "AI Agent", model: LLMModel = None,
                 tools=None, output_mode="print", max_steps=100, max_context_tokens=None,
                 context_reserve_tokens=None, memory_manager=None, name: str = None,
                 workspace_dir: str = None, skill_manager: SkillManager = None, enable_skills: bool = True,
                 runtime_info: dict = None):
        """
        使用系统提示词、模型和描述初始化 Agent。

        :param system_prompt: agent 的系统提示词。
        :param description: agent 的描述。
        :param model: agent 要使用的 LLMModel 实例。
        :param tools: agent 要使用的可选工具列表。
        :param output_mode: 控制执行进度的显示方式：
                          "print" 表示控制台输出，"logger" 表示使用 logger
        :param max_steps: agent 可以执行的最大步数（默认：100）
        :param max_context_tokens: 上下文中保留的最大 token 数（默认：None，根据模型自动计算）
        :param context_reserve_tokens: 为新请求保留的 token 数（默认：None，自动计算）
        :param memory_manager: 用于内存操作的可选 MemoryManager 实例
        :param name: [已弃用] agent 的名称（在单 agent 系统中不再使用）
        :param workspace_dir: 可选的工作区目录，用于工作区特定的技能
        :param skill_manager: 可选的 SkillManager 实例（如果为 None 且 enable_skills=True 则会自动创建）
        :param enable_skills: 是否启用技能支持（默认：True）
        :param runtime_info: 可选的运行时信息字典（包含用于动态时间的 _get_current_time 可调用对象）
        """
        self.name = name or "Agent"
        self.system_prompt = system_prompt
        self.model: LLMModel = model  # LLMModel 实例
        self.description = description
        self.tools: list = []
        self.max_steps = max_steps  # 最大工具调用步数，默认 100
        self.max_context_tokens = max_context_tokens  # 上下文中的最大 token 数
        self.context_reserve_tokens = context_reserve_tokens  # 为新请求保留的 token 数
        self.captured_actions = []  # 初始化已捕获的动作列表
        self.output_mode = output_mode
        self.last_usage = None  # 存储上次 API 响应的用量信息
        self.messages = []  # 流式模式的统一消息历史
        self.messages_lock = threading.Lock()  # 用于线程安全消息操作的锁
        self.memory_manager = memory_manager  # 用于自动内存刷新的内存管理器
        self.workspace_dir = workspace_dir  # 工作区目录
        self.enable_skills = enable_skills  # 技能启用标志
        self.runtime_info = runtime_info  # 用于动态时间更新的运行时信息
        # 可选附加指令，附加在重建后的完整系统提示词之后。
        # 由自我进化审查 agent 使用，在全上下文（工具、工作区、
        # 用户偏好、时间）之上添加其任务简介，使其既遵循用户偏好
        # 又了解自身的进化任务。
        self.extra_system_suffix = None

        # 初始化技能管理器
        self.skill_manager = None
        if enable_skills:
            if skill_manager:
                self.skill_manager = skill_manager
            else:
                # 自动创建技能管理器
                try:
                    from skills import SkillManager
                    custom_dir = os.path.join(workspace_dir, "skills") if workspace_dir else None
                    self.skill_manager = SkillManager(custom_dir=custom_dir)
                    logger.debug(f"已初始化 SkillManager，包含 {len(self.skill_manager.skills)} 个技能")
                except Exception as e:
                    logger.warning(f"初始化 SkillManager 失败：{e}")

        if tools:
            for tool in tools:
                self.add_tool(tool)

    def add_tool(self, tool: BaseTool):
        """
        向 agent 添加一个工具。

        :param tool: 要添加的工具（可以是工具实例或工具名称）
        """
        # 如果工具已经是实例，直接使用
        tool.model = self.model
        self.tools.append(tool)

    def get_skills_prompt(self, skill_filter=None) -> str:
        """
        获取要追加到系统提示词中的技能提示词。

        :param skill_filter: 可选的要包含的技能名称列表
        :return: 格式化后的技能提示词或空字符串
        """
        if not self.skill_manager:
            return ""

        try:
            return self.skill_manager.build_skills_prompt(skill_filter=skill_filter)
        except Exception as e:
            logger.warning(f"Failed to build skills prompt: {e}")
            return ""

    def get_full_system_prompt(self, skill_filter=None) -> str:
        """
        每次都从头构建完整的系统提示词。

        重新从磁盘读取 AGENT.md / USER.md / RULE.md，刷新技能、
        工具和运行时信息，使任何更改立即生效。
        出错时回退到缓存的 self.system_prompt。
        """
        try:
            from prompt import load_context_files, PromptBuilder

            if self.skill_manager:
                self.skill_manager.refresh_skills()

            context_files = load_context_files(self.workspace_dir) if self.workspace_dir else None

            try:
                from common import i18n
                lang = i18n.get_language()
            except Exception:
                lang = "zh"
            builder = PromptBuilder(workspace_dir=self.workspace_dir or "", language=lang)
            full = builder.build(
                tools=self.tools,
                context_files=context_files,
                skill_manager=self.skill_manager,
                memory_manager=self.memory_manager,
                runtime_info=self.runtime_info,
            )
            if self.extra_system_suffix:
                full = f"{full}\n\n{self.extra_system_suffix}"
            return full
        except Exception as e:
            logger.warning(f"Failed to rebuild system prompt, using cached version: {e}")
            if self.extra_system_suffix:
                return f"{self.system_prompt}\n\n{self.extra_system_suffix}"
            return self.system_prompt

    def refresh_skills(self):
        """刷新已加载的技能。"""
        if self.skill_manager:
            self.skill_manager.refresh_skills()
            logger.info(f"已刷新技能：加载了 {len(self.skill_manager.skills)} 个技能")

    def list_skills(self):
        """
        列出所有已加载的技能。

        :return: 技能条目列表或空列表
        """
        if not self.skill_manager:
            return []
        return self.skill_manager.list_skills()

    def _get_model_context_window(self) -> int:
        """
        获取模型的上下文窗口大小（以 token 为单位）。
        基于模型名称自动检测。

        模型上下文窗口：
        - Claude 3.5/3.7 Sonnet: 200K tokens
        - Claude 3 Opus: 200K tokens
        - GPT-4 Turbo/128K: 128K tokens
        - GPT-4: 8K-32K tokens
        - GPT-3.5: 16K tokens
        - DeepSeek: 64K tokens

        :return: 上下文窗口大小（以 token 为单位）
        """
        if self.model and hasattr(self.model, 'model'):
            model_name = self.model.model.lower()

            # Claude 模型 —— 200K 上下文
            if 'claude-3' in model_name or 'claude-sonnet' in model_name:
                return 200000

            # GPT-4 模型系列
            elif 'gpt-4' in model_name:
                if 'turbo' in model_name or '128k' in model_name:
                    return 128000
                elif '32k' in model_name:
                    return 32000
                else:
                    return 8000

            # GPT-3.5 模型
            elif 'gpt-3.5' in model_name:
                if '16k' in model_name:
                    return 16000
                else:
                    return 4000

            # DeepSeek 模型
            elif 'deepseek' in model_name:
                return 64000

            # Gemini 模型
            elif 'gemini' in model_name:
                if '2.0' in model_name or 'exp' in model_name:
                    return 2000000  # Gemini 2.0：200 万 token
                else:
                    return 1000000  # Gemini 1.5：100 万 token

        # 默认保守值
        return 128000

    def _get_context_reserve_tokens(self) -> int:
        """
        获取为新请求保留的 token 数量。
        通过保留缓冲区来防止上下文溢出。

        :return: 要保留的 token 数量
        """
        if self.context_reserve_tokens is not None:
            return self.context_reserve_tokens

        # 保留上下文窗口的约 10%，最小 10K，最大 200K
        context_window = self._get_model_context_window()
        reserve = int(context_window * 0.1)
        return max(10000, min(200000, reserve))

    def _estimate_message_tokens(self, message: dict) -> int:
        """
        估算消息的 token 数量。

        对中文为主的内容使用 字符数/3，对 ASCII 为主的内容使用 字符数/4，
        加上 tool_use / tool_result 结构的每块开销。

        :param message: 包含 'role' 和 'content' 的消息字典
        :return: 估算的 token 数量
        """
        content = message.get('content', '')
        if isinstance(content, str):
            return max(1, self._estimate_text_tokens(content))
        elif isinstance(content, list):
            total_tokens = 0
            for part in content:
                if not isinstance(part, dict):
                    continue
                block_type = part.get('type', '')
                if block_type == 'text':
                    total_tokens += self._estimate_text_tokens(part.get('text', ''))
                elif block_type == 'image':
                    total_tokens += 1200
                elif block_type == 'tool_use':
                    # tool_use 包含 id + name + input（JSON 编码）
                    total_tokens += 50  # 结构开销
                    input_data = part.get('input', {})
                    if isinstance(input_data, dict):
                        import json
                        input_str = json.dumps(input_data, ensure_ascii=False)
                        total_tokens += self._estimate_text_tokens(input_str)
                elif block_type == 'tool_result':
                    # tool_result 包含 tool_use_id + content
                    total_tokens += 30  # 结构开销
                    result_content = part.get('content', '')
                    if isinstance(result_content, str):
                        total_tokens += self._estimate_text_tokens(result_content)
                else:
                    # 未知块类型，保守估计
                    total_tokens += 10
            return max(1, total_tokens)
        return 1

    @staticmethod
    def _estimate_text_tokens(text: str) -> int:
        """
        估算文本字符串的 token 数量。

        中文/CJK 字符通常每个约 1.5 个 token，
        而 ASCII 每个字符约 0.25 个 token（4 字符/token）。
        我们根据字符混合情况使用加权平均值。

        :param text: 输入文本
        :return: 估算的 token 数量
        """
        if not text:
            return 0
        # 统计非 ASCII 字符（CJK、表情符号等）
        non_ascii = sum(1 for c in text if ord(c) > 127)
        ascii_count = len(text) - non_ascii
        # CJK 字符：每个约 1.5 个 token；ASCII：每个字符约 0.25 个 token
        return int(non_ascii * 1.5 + ascii_count * 0.25) + 1

    def _find_tool(self, tool_name: str):
        """查找并返回具有指定名称的工具"""
        for tool in self.tools:
            if tool.name == tool_name:
                # 只有预处理阶段工具可以主动调用
                if tool.stage == ToolStage.PRE_PROCESS:
                    tool.model = self.model
                    tool.context = self  # 设置工具上下文
                    return tool
                else:
                    # 如果是后处理工具，返回 None 以防止直接调用
                    logger.warning(f"工具 {tool_name} 是后处理工具，不能直接调用。")
                    return None
        return None

    # 基于模式的输出函数
    def output(self, message="", end="\n"):
        if self.output_mode == "print":
            print(message, end=end)
        elif message:
            logger.info(message)

    def _execute_post_process_tools(self):
        """执行所有后处理阶段的工具"""
        # 获取所有后处理阶段工具
        post_process_tools = [tool for tool in self.tools if tool.stage == ToolStage.POST_PROCESS]

        # 执行每个工具
        for tool in post_process_tools:
            # 设置工具上下文
            tool.context = self

            # 记录执行计时的开始时间
            start_time = time.time()

            # 执行工具（使用空参数，工具会从上下文中提取所需信息）
            result = tool.execute({})

            # 计算执行时间
            execution_time = time.time() - start_time

            # 捕获工具使用情况以进行追踪
            self.capture_tool_use(
                tool_name=tool.name,
                input_params={},  # 后处理工具通常不接受参数
                output=result.result,
                status=result.status,
                error_message=str(result.result) if result.status == "error" else None,
                execution_time=execution_time
            )

            # 记录结果
            if result.status == "success":
                # 以所需格式打印工具执行结果
                self.output(f"\n🛠️ {tool.name}: {json.dumps(result.result)}")
            else:
                # 在打印模式下输出失败信息
                self.output(f"\n🛠️ {tool.name}: {json.dumps({'status': 'error', 'message': str(result.result)})}")

    def capture_tool_use(self, tool_name, input_params, output, status, thought=None, error_message=None,
                         execution_time=0.0):
        """
        捕获工具使用动作。

        :param thought: 思考内容
        :param tool_name: 所使用的工具名称
        :param input_params: 传递给工具的参数
        :param output: 工具的输出
        :param status: 工具执行的状态
        :param error_message: 工具执行失败时的错误消息
        :param execution_time: 执行工具所花费的时间
        """
        tool_result = ToolResult(
            tool_name=tool_name,
            input_params=input_params,
            output=output,
            status=status,
            error_message=error_message,
            execution_time=execution_time
        )

        action = AgentAction(
            agent_id=self.id if hasattr(self, 'id') else str(id(self)),
            agent_name=self.name,
            action_type=AgentActionType.TOOL_USE,
            tool_result=tool_result,
            thought=thought
        )

        self.captured_actions.append(action)

        return action

    def run_stream(self, user_message: str, on_event=None, clear_history: bool = False,
                   skill_filter=None, cancel_event=None) -> str:
        """
        执行单个 agent 的流式任务（基于工具调用）

        此方法支持：
        - 流式输出
        - 基于工具调用的多轮推理
        - 事件回调
        - 跨调用的持久化对话历史
        - 通过 ``cancel_event`` 实现用户发起的取消

        参数：
            user_message: 用户消息
            on_event: 事件回调函数 callback(event: dict)
                     event = {"type": str, "timestamp": float, "data": dict}
            clear_history: 如果为 True，在此调用前清空对话历史（默认：False）
            skill_filter: 可选的要在此次运行中包含的技能名称列表
            cancel_event: 可选的 threading.Event，在 agent 检查点轮询。
                设置后，循环会在下一个安全点退出，注入一条
                "[已由用户中断]" 的 assistant 说明，并返回
                部分响应。``messages`` 保持有效状态
                （tool_use/tool_result 配对被保留）。

        返回：
            最终响应文本

        示例：
            # 带记忆的多轮对话
            response1 = agent.run_stream("我的名字是 Alice")
            response2 = agent.run_stream("我叫什么名字？")  # 会记得 Alice

            # 不带记忆的单轮对话
            response = agent.run_stream("你好", clear_history=True)
        """
        # 如果请求，则清空历史
        if clear_history:
            with self.messages_lock:
                self.messages = []

        # 获取要使用的模型
        if not self.model:
            raise ValueError("没有可用的 agent 模型")

        # 获取包含技能的完整系统提示词
        full_system_prompt = self.get_full_system_prompt(skill_filter=skill_filter)

        # 为此次执行创建消息副本以避免并发修改
        # 记录原始长度以追踪哪些消息是新增的
        with self.messages_lock:
            messages_copy = self.messages.copy()
            original_length = len(self.messages)

        # 从配置中获取 max_context_turns
        from config import conf
        max_context_turns = conf().get("agent_max_context_turns", 20)

        # 使用复制的消息历史创建流执行器
        executor = AgentStreamExecutor(
            agent=self,
            model=self.model,
            system_prompt=full_system_prompt,
            tools=self.tools,
            max_turns=self.max_steps,
            on_event=on_event,
            messages=messages_copy,  # 传递复制的消息历史
            max_context_turns=max_context_turns,
            cancel_event=cancel_event,
        )

        # 执行
        try:
            response = executor.run_stream(user_message)
        except Exception:
            # 如果执行器清空了其消息（上下文溢出/消息格式错误），
            # 同步回 Agent 自己的消息列表，以便下一次请求
            # 重新开始而不是永远遇到相同的溢出。
            if len(executor.messages) == 0:
                with self.messages_lock:
                    self.messages.clear()
                    logger.info("[Agent] 在执行器恢复后清空了 Agent 消息历史")
            raise

        # 将执行器的消息同步回 agent（线程安全）。
        # 如果执行器修剪了上下文，其消息列表短于
        # original_length，因此我们必须替换而非追加。
        with self.messages_lock:
            self.messages = list(executor.messages)
            # 追踪此运行中新增的消息（用户查询 + 所有 assistant/工具消息）
            # original_length 可能在修剪后超过 executor.messages 的长度
            trim_adjusted_start = min(original_length, len(executor.messages))
            self._last_run_new_messages = list(executor.messages[trim_adjusted_start:])

        # 存储执行器引用，以便 agent_bridge 访问 files_to_send
        self.stream_executor = executor

        # 执行所有后处理工具
        self._execute_post_process_tools()

        return response

    def clear_history(self):
        """清空对话历史和已捕获的动作"""
        self.messages = []
        self.captured_actions = []
