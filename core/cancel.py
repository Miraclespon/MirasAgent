"""
取消令牌注册表，用于中止正在运行的 agent 任务。

用户取消（网页取消按钮、/cancel 命令）会设置一个 threading.Event，
agent 主循环在安全检查点轮询该事件。令牌以 request_id 为键（首选），
并以 session_id 作为后备追踪。任务完成后释放条目，以保持注册表有界。

无项目依赖 —— 可从任何层导入，不会造成循环导入。
"""

from __future__ import annotations

import threading
from typing import Dict, Optional


class AgentCancelledError(Exception):
    """当请求停止时在 agent 循环内部抛出。

    agent 流执行器捕获此异常，向消息历史中注入一条"[已中断]"说明
    （保持 tool_use/tool_result 的完整性）并向调用者返回部分响应。
    """


class _CancelEntry:
    __slots__ = ("event", "session_id")

    def __init__(self, session_id: Optional[str]):
        self.event = threading.Event()
        self.session_id = session_id


class CancelTokenRegistry:
    """进程内注册表，将 request_id 映射到取消 Event。

    线程安全。通过模块级 ``_registry`` 实现单例。
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._by_request: Dict[str, _CancelEntry] = {}
        # session_id -> 当前正在运行的 request_id 集合（通常为 1 个）。
        self._by_session: Dict[str, set] = {}

    def register(self, request_id: str, session_id: Optional[str] = None) -> threading.Event:
        """创建（或返回已有的）请求取消事件。

        返回调用者应通过 ``is_set()`` 轮询的 threading.Event。
        """
        if not request_id:
            return threading.Event()
        with self._lock:
            entry = self._by_request.get(request_id)
            if entry is None:
                entry = _CancelEntry(session_id)
                self._by_request[request_id] = entry
                if session_id:
                    self._by_session.setdefault(session_id, set()).add(request_id)
            return entry.event

    def get_event(self, request_id: str) -> Optional[threading.Event]:
        if not request_id:
            return None
        with self._lock:
            entry = self._by_request.get(request_id)
            return entry.event if entry else None

    def cancel_request(self, request_id: str) -> bool:
        """触发特定请求的取消操作。匹配到时返回 True。"""
        if not request_id:
            return False
        with self._lock:
            entry = self._by_request.get(request_id)
        if entry is None:
            return False
        entry.event.set()
        return True

    def cancel_session(self, session_id: str) -> int:
        """触发会话中所有正在运行的请求的取消操作。

        返回已取消的请求数量（如果没有正在运行的请求则返回 0）。
        """
        if not session_id:
            return 0
        with self._lock:
            request_ids = list(self._by_session.get(session_id, ()))
            entries = [self._by_request[r] for r in request_ids if r in self._by_request]
        for entry in entries:
            entry.event.set()
        return len(entries)

    def unregister(self, request_id: str) -> None:
        """在 agent 运行完成后移除条目。可安全重复调用。"""
        if not request_id:
            return
        with self._lock:
            entry = self._by_request.pop(request_id, None)
            if entry and entry.session_id:
                bucket = self._by_session.get(entry.session_id)
                if bucket is not None:
                    bucket.discard(request_id)
                    if not bucket:
                        self._by_session.pop(entry.session_id, None)

    def has_active(self, session_id: str) -> bool:
        if not session_id:
            return False
        with self._lock:
            bucket = self._by_session.get(session_id)
            return bool(bucket)


_registry = CancelTokenRegistry()


def get_cancel_registry() -> CancelTokenRegistry:
    """模块级访问器，获取单例注册表。"""
    return _registry
