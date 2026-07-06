"""MCP Transport 抽象层 — stdio 和 Streamable HTTP 两种实现。"""

from __future__ import annotations

import json as _json
import subprocess
import urllib.request
import urllib.error
from abc import ABC, abstractmethod


class McpTransport(ABC):
    """MCP Transport 抽象基类。"""

    @abstractmethod
    def send(self, request: dict) -> dict:
        """发送 JSON-RPC 请求，返回响应 dict。"""
        ...

    @abstractmethod
    def close(self) -> None:
        """关闭连接，释放资源。"""
        ...


class StdioTransport(McpTransport):
    """启动子进程，通过 stdin/stdout 发送 JSON-RPC 请求。"""

    def __init__(self, command: str, args: list[str] | None = None):
        self._command = command
        self._args = args or []
        self._process: subprocess.Popen | None = None

    def connect(self) -> None:
        self._process = subprocess.Popen(
            [self._command] + self._args,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )

    def send(self, request: dict) -> dict:
        if self._process is None:
            self.connect()
        payload = _json.dumps(request, ensure_ascii=False) + "\n"
        self._process.stdin.write(payload)
        self._process.stdin.flush()
        line = self._process.stdout.readline()
        return _json.loads(line)

    def close(self) -> None:
        if self._process:
            try:
                self._process.stdin.close()
                self._process.wait(timeout=5)
            except Exception:
                self._process.kill()
            self._process = None


class HttpTransport(McpTransport):
    """Streamable HTTP 传输 — POST 发送请求，返回 JSON 响应。"""

    def __init__(self, url: str, headers: dict[str, str] | None = None):
        self._url = url
        self._headers = headers or {}
        self._headers.setdefault("Content-Type", "application/json")

    def send(self, request: dict) -> dict:
        data = _json.dumps(request, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            self._url, data=data, headers=self._headers, method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                body = resp.read().decode("utf-8")
                return _json.loads(body)
        except urllib.error.URLError as e:
            raise ConnectionError(f"HTTP transport error: {e}") from e

    def close(self) -> None:
        pass
