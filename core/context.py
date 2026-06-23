class TeamContext:
    def __init__(self, name: str, description: str, rule: str, agents: list, max_steps: int = 100):
        """
        使用名称、描述、规则、代理列表和用户问题初始化 TeamContext。
        :param name: 组上下文的名称。
        :param description: 组上下文的描述。
        :param rule: 组上下文的管理规则。
        :param agents: 上下文中的代理列表。
        """
        self.name = name
        self.description = description
        self.rule = rule
        self.agents = agents
        self.user_task = ""  # 向后兼容
        self.task = None  # 将是一个 Task 实例
        self.model = None  # 将是一个 LLMModel 实例
        self.task_short_name = None  # 存储任务目录名称
        # 已执行的代理列表
        self.agent_outputs: list = []
        self.current_steps = 0
        self.max_steps = max_steps


class AgentOutput:
    def __init__(self, agent_name: str, output: str):
        self.agent_name = agent_name
        self.output = output