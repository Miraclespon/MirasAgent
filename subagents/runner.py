"""SubAgentRunner — 异步执行子智能体任务。"""

from __future__ import annotations

import asyncio

from config import client, MODEL
from subagents.config import MAX_TURNS
from subagents.spec import SubAgentSpec


class SubAgentRunner:
    """异步执行子智能体任务。

    单个子智能体：拿到 spec → 用自己的 system_prompt + 工具
    → astream 循环 → 直到 stop_reason != 'tool_use' → 返回最终文本。

    LLM 调用通过 asyncio.to_thread() 包装同步 client，
    工具执行同步进行（匹配 BaseTool 接口）。
    """

    def __init__(self, max_turns: int = MAX_TURNS):
        self.max_turns = max_turns

    async def run(self, spec: SubAgentSpec, task_description: str) -> str:
        """执行单个子智能体，返回最终文本结果。"""
        from tools import ToolManager

        mgr = ToolManager()
        tool_names = list(spec.tools)

        # 构建工具 schema 和 handler 映射
        tool_schemas = [
            mgr.get_tool_schema(name)
            for name in tool_names
            if name in mgr.tool_classes
        ]
        handlers = {}
        for name in tool_names:
            tool = mgr.create_tool(name)
            if tool:
                handlers[name] = tool

        # 禁止递归：子智能体不能调用 subagent 工具
        handlers.pop("subagent", None)
        tool_schemas = [t for t in tool_schemas if t.get("name") != "subagent"]

        messages: list[dict] = [{"role": "user", "content": task_description}]

        # ── astream 循环 ──
        for _ in range(self.max_turns):
            response = await asyncio.to_thread(
                client.messages.create,
                model=spec.model or MODEL,
                system=spec.system_prompt,
                messages=messages,
                tools=tool_schemas,
                max_tokens=8000,
            )
            messages.append({"role": "assistant", "content": response.content})

            if response.stop_reason != "tool_use":
                break

            # 执行工具调用
            results = []
            for block in response.content:
                if block.type != "tool_use":
                    continue
                handler = handlers.get(block.name)
                if handler:
                    try:
                        result = handler.execute(**block.input)
                        output = str(result.result)
                    except Exception as e:
                        output = f"Error executing {block.name}: {e}"
                else:
                    output = f"Unknown tool: {block.name}"
                results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": output,
                })
            messages.append({"role": "user", "content": results})

        # ── 提取最终文本 ──
        for msg in reversed(messages):
            if msg["role"] == "assistant":
                text = self._extract_text(msg["content"])
                if text:
                    return text
        return "Subagent stopped without final answer."

    async def run_concurrent(
        self, tasks: list[tuple[SubAgentSpec, str]],
    ) -> list[str]:
        """并发执行多个子智能体，用 asyncio.gather() 调度。"""
        return await asyncio.gather(
            *[self.run(spec, desc) for spec, desc in tasks]
        )

    @staticmethod
    def _extract_text(content) -> str:
        if isinstance(content, list):
            return "\n".join(
                b.text for b in content
                if getattr(b, "type", None) == "text"
            )
        return str(content)
