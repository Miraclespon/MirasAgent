"""读写锁 — 保护记忆系统的并发读写。

策略：
- 多读者共存
- 写者独占，有写者等待时阻塞新读者（防写饥饿）
- 读者可降级，但不可升级（防死锁）
- 所有 acquire 带 timeout
"""

from __future__ import annotations

import threading
import time
from contextlib import contextmanager


class RWLock:
    """写优先读写锁。

    用法：
        rwlock = RWLock()

        with rwlock.read_lock(timeout=5.0):
            # 读操作

        with rwlock.write_lock(timeout=5.0):
            # 写操作
    """

    def __init__(self):
        self._readers = 0
        self._writers_waiting = 0
        self._write_owner = False
        self._cond = threading.Condition(threading.Lock())

    @contextmanager
    def read_lock(self, timeout: float | None = None):
        """获取读锁。多读者共享，有写者排队时阻塞。"""
        acquired = self._acquire_read(timeout)
        if not acquired:
            raise TimeoutError(f"RWLock read acquire timeout after {timeout}s")
        try:
            yield
        finally:
            self._release_read()

    @contextmanager
    def write_lock(self, timeout: float | None = None):
        """获取写锁。独占，等所有读者释放。"""
        acquired = self._acquire_write(timeout)
        if not acquired:
            raise TimeoutError(f"RWLock write acquire timeout after {timeout}s")
        try:
            yield
        finally:
            self._release_write()

    def _acquire_read(self, timeout: float | None) -> bool:
        deadline = (time.monotonic() + timeout) if timeout is not None else None
        with self._cond:
            while self._write_owner or self._writers_waiting > 0:
                if deadline is not None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        return False
                    self._cond.wait(timeout=remaining)
                else:
                    self._cond.wait()
            self._readers += 1
        return True

    def _release_read(self):
        with self._cond:
            self._readers -= 1
            if self._readers == 0:
                self._cond.notify_all()

    def _acquire_write(self, timeout: float | None) -> bool:
        deadline = (time.monotonic() + timeout) if timeout is not None else None
        with self._cond:
            self._writers_waiting += 1
            try:
                while self._write_owner or self._readers > 0:
                    if deadline is not None:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            return False
                        self._cond.wait(timeout=remaining)
                    else:
                        self._cond.wait()
                self._write_owner = True
            finally:
                self._writers_waiting -= 1
        return True

    def _release_write(self):
        with self._cond:
            self._write_owner = False
            self._cond.notify_all()
