"""SubAgentRunner — 异步执行子智能体任务。"""

from __future__ import annotations

import asyncio

from config import client, MODEL
from subagents.config import MAX_TURNS
from subagents.spec import SubAgentSpec
from subagents.events import SubAgentState
from subagents.state import RunState
from subagents.prompt import build_subagent_system_prompt


class SubAgentRunner:
    """异步执行子智能体任务。

    单个子智能体：拿到 spec → 用自己的 system_prompt + 工具
    → astream 循环 → 直到 stop_reason != 'tool_use' → 返回最终文本。

    LLM 调用通过 asyncio.to_thread() 包装同步 client，
    工具执行同步进行（匹配 BaseTool 接口）。
    """

    def __init__(self, max_turns: int = MAX_TURNS):
        self.max_turns = max_turns

    async def run(self, spec: SubAgentSpec, task_description: str,
                  run_id: str = "") -> str:
        """执行单个子智能体，返回最终文本结果。"""
        import uuid
        import json as _json

        from subagents.checkpoint import get_checkpoint_manager

        if not run_id:
            run_id = f"sub_{uuid.uuid4().hex[:6]}"

        ckpt = get_checkpoint_manager()
        tool_calls_done: list[str] = []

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

        print(f"  \033[95m[sub:{spec.name}]\033[0m started: {task_description[:80]}...")

        system_prompt = build_subagent_system_prompt(spec, tool_schemas)

        # ── astream 循环 ──
        for turn in range(self.max_turns):
            response = await asyncio.to_thread(
                client.messages.create,
                model=spec.model or MODEL,
                system=system_prompt,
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
                    # ── 权限检查 ──
                    tool_risk = getattr(handler, "risk_level", 4)
                    if tool_risk > spec.max_risk:
                        print(f"  \033[91m[sub:{spec.name}]\033[0m blocked: {block.name}"
                              f"({str(dict(block.input))[:120]}) [L{tool_risk} > L{spec.max_risk}]")
                        from subagents.event_bus import get_bus, EventBus
                        bus = get_bus()
                        # 预生成 event_id，确保 checkpoint 和 bus 用同一个 ID
                        event_id = f"evt_{uuid.uuid4().hex[:8]}"
                        # 保存当前的Agent状态
                        state = SubAgentState(
                            messages=list(messages),
                            spec_name=spec.name,
                            pending_block_id=block.id,
                            pending_block_tool=block.name,
                            pending_block_args=dict(block.input),
                            turns_used=turn,
                            run_id=run_id,
                            messages_json=_json.dumps(messages, default=str),
                            event_id=event_id,
                        )
                        ckpt.save(RunState(
                            run_id=run_id,
                            spec_name=spec.name,
                            task_description=task_description,
                            messages_json=_json.dumps(messages, default=str),
                            turns_used=turn,
                            tool_calls_done=list(tool_calls_done),
                            pending_block={
                                "event_id": event_id,
                                "tool": block.name,
                                "args": dict(block.input),
                                "risk_level": tool_risk,
                                "max_risk": spec.max_risk,
                            },
                        ))
                        # 发送权限请求（用预生成的 event_id，不再由 bus 内部生成）
                        state = bus.emit_with_id(event_id, "permission_required", {
                            "tool": block.name,
                            "args": dict(block.input),
                            "risk_level": tool_risk,
                            "max_risk": spec.max_risk,
                        }, state)
                        raise state

                    print(f"  \033[90m[sub:{spec.name}]\033[0m {block.name}({str(dict(block.input))[:80]})")
                    try:
                        result = handler.execute(**block.input)
                        output = str(result.result)
                        tool_calls_done.append(
                            f"{block.name}:{str(dict(block.input))[:80]}"
                        )
                        ckpt.save(RunState(
                            run_id=run_id,
                            spec_name=spec.name,
                            task_description=task_description,
                            messages_json=_json.dumps(messages, default=str),
                            turns_used=turn,
                            tool_calls_done=list(tool_calls_done),
                            pending_block=None,
                        ))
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

        # 正常完成，清理快照
        ckpt.delete(run_id)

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

    async def resume(self, state: SubAgentState, approved: bool,
                     reason: str = "") -> str:
        """从暂停点恢复执行。

        state 中包含暂停前的消息历史，最后一条是 assistant 消息
        （含待裁决的 tool_use）。恢复时：
        - approved=True: 执行该工具，结果注入 messages
        - approved=False: 注入拒绝消息，子智能体继续推理
        """
        import json as _json
        import uuid

        from subagents.checkpoint import get_checkpoint_manager

        ckpt = get_checkpoint_manager()
        tool_calls_done: list[str] = []

        from tools import ToolManager
        from subagents import get_registry

        registry = get_registry()
        spec = registry.get(state.spec_name) if registry else None
        if spec is None:
            raise ValueError(
                f"Spec '{state.spec_name}' not found in registry"
            )

        mgr = ToolManager()
        tool_names = list(spec.tools)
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
        handlers.pop("subagent", None)
        tool_schemas = [t for t in tool_schemas if t.get("name") != "subagent"]

        messages = state.messages

        # 注入审批结果
        if approved:
            handler = handlers.get(state.pending_block_tool)
            if handler:
                try:
                    result = handler.execute(**state.pending_block_args)
                    result_content = str(result.result)
                except Exception as e:
                    result_content = (
                        f"Error executing {state.pending_block_tool}: {e}"
                    )
            else:
                result_content = f"Unknown tool: {state.pending_block_tool}"
        else:
            result_content = (
                f"Permission denied by main agent: {reason}"
            )

        messages.append({"role": "user", "content": [{
            "type": "tool_result",
            "tool_use_id": state.pending_block_id,
            "content": result_content,
        }]})

        if approved and state.pending_block_tool:
            tool_calls_done.append(
                f"{state.pending_block_tool}:{str(state.pending_block_args)[:80]}"
            )

        # 继续循环
        system_prompt = build_subagent_system_prompt(spec, tool_schemas)
        remaining = self.max_turns - state.turns_used
        for _turn in range(remaining):
            response = await asyncio.to_thread(
                client.messages.create,
                model=spec.model or MODEL,
                system=system_prompt,
                messages=messages,
                tools=tool_schemas,
                max_tokens=8000,
            )
            messages.append(
                {"role": "assistant", "content": response.content}
            )

            if response.stop_reason != "tool_use":
                break

            results = []
            for block in response.content:
                if block.type != "tool_use":
                    continue
                handler = handlers.get(block.name)
                if handler:
                    tool_risk = getattr(handler, "risk_level", 4)
                    if tool_risk > spec.max_risk:
                        from subagents.event_bus import get_bus
                        bus = get_bus()
                        event_id = f"evt_{uuid.uuid4().hex[:8]}"
                        next_state = SubAgentState(
                            messages=list(messages),
                            spec_name=spec.name,
                            pending_block_id=block.id,
                            pending_block_tool=block.name,
                            pending_block_args=dict(block.input),
                            turns_used=state.turns_used + _turn + 1,
                            run_id=state.run_id,
                            messages_json=_json.dumps(messages, default=str),
                            event_id=event_id,
                        )
                        ckpt.save(RunState(
                            run_id=state.run_id,
                            spec_name=spec.name,
                            task_description="(resumed)",
                            messages_json=_json.dumps(messages, default=str),
                            turns_used=state.turns_used + _turn + 1,
                            tool_calls_done=list(tool_calls_done),
                            pending_block={
                                "event_id": event_id,
                                "tool": block.name,
                                "args": dict(block.input),
                                "risk_level": tool_risk,
                                "max_risk": spec.max_risk,
                            },
                        ))
                        state = bus.emit_with_id(event_id, "permission_required", {
                            "tool": block.name,
                            "args": dict(block.input),
                            "risk_level": tool_risk,
                            "max_risk": spec.max_risk,
                        }, next_state)
                        raise state

                    try:
                        result = handler.execute(**block.input)
                        output = str(result.result)
                        tool_calls_done.append(
                            f"{block.name}:{str(dict(block.input))[:80]}"
                        )
                        ckpt.save(RunState(
                            run_id=state.run_id,
                            spec_name=spec.name,
                            task_description="(resumed)",
                            messages_json=_json.dumps(messages, default=str),
                            turns_used=state.turns_used + _turn + 1,
                            tool_calls_done=list(tool_calls_done),
                            pending_block=None,
                        ))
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

        # 正常完成，清理快照
        ckpt.delete(state.run_id)

        for msg in reversed(messages):
            if msg["role"] == "assistant":
                text = self._extract_text(msg["content"])
                if text:
                    return text
        return "Subagent stopped without final answer."

    @staticmethod
    def _extract_text(content) -> str:
        if isinstance(content, list):
            return "\n".join(
                b.text for b in content
                if getattr(b, "type", None) == "text"
            )
        return str(content)
