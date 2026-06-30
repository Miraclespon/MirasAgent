"""
从用户 query 中提取技能所需参数。
"""

from __future__ import annotations

import json
from typing import Dict, Any, List, Optional, Callable

from type.skills_types import ParamDef


class ParameterMapper:
    """基于技能参数 schema 从用户输入中提取参数。"""

    def __init__(self, llm_call: Callable[[str], str]):
        """
        llm_call: 调用 Agent LLM 的函数，接收 prompt 返回文本响应。
                  调用方注入自己的 LLM 客户端。
        """
        self._llm = llm_call

    def extract(self, query: str,
                params_schema: Optional[List[ParamDef]] = None) -> dict:
        """
        从 query 中提取参数。

        params_schema: 技能定义的参数列表。为 None 或空时返回 {}。
        返回: {"param_name": value, ...}
        """
        if not params_schema:
            return {}

        prompt = self._build_extraction_prompt(query, params_schema)
        raw = self._llm(prompt)

        try:
            raw = raw.strip()
            if raw.startswith("```"):
                lines = raw.split("\n")
                raw = "\n".join(
                    line for line in lines
                    if not line.startswith("```")
                ).strip()
            params = json.loads(raw)
            if not isinstance(params, dict):
                return {}
        except json.JSONDecodeError:
            return {}

        validated = {}
        for p in params_schema:
            value = params.get(p.name)
            if value is not None:
                validated[p.name] = value
            elif p.required:
                validated[p.name] = None

        return validated

    def _build_extraction_prompt(self, query: str,
                                  params_schema: List[ParamDef]) -> str:
        schema_lines = []
        for p in params_schema:
            req = "(必填)" if p.required else "(可选)"
            schema_lines.append(
                f"  - {p.name}: {p.type} {req} — {p.description}"
            )

        return (
            f"从用户输入中提取以下参数，以 JSON 格式返回键值对。\n\n"
            f"参数定义：\n"
            f"{chr(10).join(schema_lines)}\n\n"
            f"用户输入：{query}\n\n"
            f'只返回 JSON，不要其他内容。例如：{{"param1": "value1", "param2": 123}}'
        )
