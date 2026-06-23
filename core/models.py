"""
Agent 系统的模型模块。
提供工具和桥接集成所需的基本模型类。
"""

from typing import Any, Dict, List, Optional


class LLMRequest:
    """LLM 操作的请求模型"""
    
    def __init__(self, messages: List[Dict[str, str]] = None, model: Optional[str] = None,
                 temperature: float = 0.7, max_tokens: Optional[int] = None, 
                 stream: bool = False, tools: Optional[List] = None, **kwargs):
        self.messages = messages or []
        self.model = model
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.stream = stream
        self.tools = tools
        # 允许额外属性
        for key, value in kwargs.items():
            setattr(self, key, value)


class LLMModel:
    """LLM 模型的基类"""

    def __init__(self, model: str = None, **kwargs):
        self.model = model
        self.config = kwargs

    def call(self, request: LLMRequest):
        """
        使用请求调用模型。
        这是一个占位实现。
        """
        raise NotImplementedError("LLMModel.call 未在此上下文中实现")

    def call_stream(self, request: LLMRequest):
        """
        以流式方式调用模型。
        这是一个占位实现。
        """
        raise NotImplementedError("LLMModel.call_stream 未在此上下文中实现")


class ModelFactory:
    """用于创建模型实例的工厂类"""

    @staticmethod
    def create_model(model_type: str, **kwargs):
        """
        根据类型创建模型实例。
        这是一个占位实现。
        """
        raise NotImplementedError("ModelFactory.create_model 未在此上下文中实现")