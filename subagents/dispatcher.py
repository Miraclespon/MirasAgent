"""Dispatcher — 后台异步派发子智能体，主智能体不阻塞。"""

from __future__ import annotations

import asyncio
import threading
import uuid

from subagents.spec import SubAgentSpec
from subagents.runner import SubAgentRunner
from subagents.events import PauseExecution

# 全局状态
# key: dispatch_id,  value: thread
_running: dict[str, threading.Thread] = {}
# key: dispatch_id,  value: subagent_result
_done: dict[str, str] = {}
_lock = threading.Lock()


def dispatch(spec: SubAgentSpec, description: str,
             runner: SubAgentRunner) -> str:
    """启动后台线程执行子智能体，返回 dispatch_id。"""
    dispatch_id = f"sub_{uuid.uuid4().hex[:6]}"

    def _run():
        try:
            # 调用 SubAgent 的 run() 进行Loop循环
            output = asyncio.run(runner.run(spec, description, run_id=dispatch_id))
            with _lock:
                _done[dispatch_id] = output
                from subagents.checkpoint import get_checkpoint_manager
                get_checkpoint_manager().delete(dispatch_id)
        except PauseExecution as pause:
            from utils.utils import create_xml
            lines = [
                f"event_id: {pause.event_id}",
                f"event_type: {pause.event_type}",
                f"subagent: {spec.name}",
                f"tool: {pause.payload.get('tool')}",
                f"args: {pause.payload.get('args')}",
                f"risk_level: L{pause.payload.get('risk_level')}",
                f"max_risk: L{pause.payload.get('max_risk')}",
            ]
            paused_xml = create_xml("subagent_paused", lines=lines)
            instruction = (
                f"Call resolve_event(event_id=\"{pause.event_id}\", "
                f"approved=True/False, reason=\"...\") "
                f"to approve or deny this operation."
            )
            with _lock:
                # 作为一条“伪完成消息”存入_done中，之后主Agent会通过collect_results查到这个消息
                _done[dispatch_id] = f"{paused_xml}\n{instruction}"
        except Exception as e:
            with _lock:
                _done[dispatch_id] = f"Subagent error: {e}"
                from subagents.checkpoint import get_checkpoint_manager
                get_checkpoint_manager().delete(dispatch_id)
        finally:
            with _lock:
                _running.pop(dispatch_id, None)

    t = threading.Thread(target=_run, daemon=True, name=f"subagent-{spec.name}")
    with _lock:
        _running[dispatch_id] = t
    t.start()

    print(f"  \033[95m[dispatch]\033[0m {spec.name} → {dispatch_id} ({description[:60]}...)")
    return dispatch_id


def collect_results() -> dict[str, str]:
    """取出所有已完成的子智能体结果并清空。线程安全。"""
    with _lock:
        results = dict(_done)
        _done.clear()
    return results


def pending_count() -> int:
    with _lock:
        return len(_running)
