from enum import Enum
from typing import Any, Optional
from common.log import logger
import copy  # 未使用，保留用于兼容


class ToolStage(Enum):
    """工具决策阶段枚举"""
    PRE_PROCESS = "pre_process"  # 需要代理主动选择的工具
    POST_PROCESS = "post_process"  # 在 final_answer 后自动执行的工具


class ToolResult:
    """工具执行结果"""
    
    def __init__(self, status: str = None, result: Any = None, ext_data: Any = None):
        self.status = status
        self.result = result
        self.ext_data = ext_data

    @staticmethod
    def success(result, ext_data: Any = None):
        return ToolResult(status="success", result=result, ext_data=ext_data)

    @staticmethod
    def fail(result, ext_data: Any = None):
        return ToolResult(status="error", result=result, ext_data=ext_data)


class BaseTool:
    """所有工具的基类。"""

    # 默认决策阶段为预处理
    stage = ToolStage.PRE_PROCESS

    # 类属性必须被继承
    name: str = "base_tool"
    description: str = "Base tool"
    params: dict = {}  # 存储 JSON Schema
    model: Optional[Any] = None  # LLM 模型实例，类型取决于 bot 实现
    progress_callback = None

    def report_progress(self, message: str):
        callback = getattr(self, "progress_callback", None)
        if not callback:
            return
        try:
            callback(str(message))
        except Exception as e:
            logger.debug(f"[{self.name}] progress callback failed: {e}")

    @classmethod
    def get_json_schema(cls) -> dict:
        """获取工具的标准描述"""
        return {
            "name": cls.name,
            "description": cls.description,
            "parameters": cls.params
        }

    def execute_tool(self, params: dict) -> ToolResult:
        try:
            return self.execute(params)
        except Exception as e:
            logger.error(e)

    def execute(self, params: dict) -> ToolResult:
        """需要子类实现的具体逻辑"""
        raise NotImplementedError

    @classmethod
    def _parse_schema(cls) -> dict:
        """将 JSON Schema 转换为 Pydantic 字段"""
        fields = {}
        for name, prop in cls.params["properties"].items():
            # 将 JSON Schema 类型转换为 Python 类型
            type_map = {
                "string": str,
                "number": float,
                "integer": int,
                "boolean": bool,
                "array": list,
                "object": dict
            }
            fields[name] = (
                type_map[prop["type"]],
                prop.get("default", ...)
            )
        return fields

    def should_auto_execute(self, context) -> bool:
        """
        根据上下文判断是否应自动执行此工具。

        :param context: 代理上下文
        :return: 如果应执行工具则返回 True，否则返回 False
        """
        # 仅处于后处理阶段的工具会自动执行
        return self.stage == ToolStage.POST_PROCESS

    def close(self):
        """
        关闭工具使用的所有资源。
        需要清理资源（如浏览器连接、文件句柄等）的工具应重写此方法。

        默认情况下，此方法不执行任何操作。
        """
        pass
