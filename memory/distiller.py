"""记忆蒸馏模块 — 跨四类提炼核心记忆。

蒸馏是唯一跨越四类边界操作，将四类记忆文件的精华提炼进 core.md。
锁策略（防死锁关键）：
1. 读锁 → 读取所有 .md 文件（快照）
2. 释放读锁 → LLM 调用（耗时操作不持锁）
3. 写锁 → 覆写 core.md + dreams（与写入互斥）
"""

from __future__ import annotations

import re
import threading
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from memory.config import MemoryConfig
from memory.lock import RWLock
from memory.store import list_memory_files, read_memory_file
from prompt.memory_prompts import DISTILLATION_SYSTEM_PROMPT, DISTILLATION_USER_TEMPLATE
from type.memory_types import DistillResult


class MemoryDistiller:
    """蒸馏 — 唯一跨四类操作。异步执行，不阻塞对话。"""

    def __init__(self, rwlock: RWLock, config: MemoryConfig | None = None):
        self.rwlock = rwlock
        self.config = config or MemoryConfig()
        self._llm_call: Callable[[str], str] | None = None
        self._distill_running: bool = False

    def set_llm(self, llm_callable: Callable[[str], str]) -> None:
        """注入 LLM 调用函数。"""
        self._llm_call = llm_callable

    @property
    def is_distilling(self) -> bool:
        return self._distill_running

    def should_distill(self) -> bool:
        """任一类文件数 >= threshold 时返回 True。"""
        for mem_type in ["user", "feedback", "project", "reference"]:
            files = list_memory_files(mem_type)
            if len(files) >= self.config.distill_threshold:
                return True
        return False

    def distill(self) -> DistillResult:
        """执行蒸馏（同步调用，由外部包裹异步线程）。"""
        if not self._llm_call:
            return DistillResult(success=False)

        # 阶段 1: 读锁 → 读取所有记忆文件（快照）
        with self.rwlock.read_lock(timeout=10.0):
            memory_files_content = []
            for mem_type in ["user", "feedback", "project", "reference"]:
                for fp in list_memory_files(mem_type):
                    try:
                        content = read_memory_file(str(fp))
                        memory_files_content.append(f"## {fp}\n\n{content}")
                    except Exception:
                        pass

            core_path = Path(self.config.memory_dir) / "core.md"
            core_content = ""
            if core_path.exists():
                core_content = core_path.read_text(encoding="utf-8")

        # 读锁在此释放 — 后续 LLM 调用不持锁

        # 阶段 2: 无锁 → LLM 调用（耗时操作）
        prompt = DISTILLATION_USER_TEMPLATE.format(
            core_content=core_content or "(无)",
            memory_files="\n\n---\n\n".join(memory_files_content),
        )
        try:
            response = self._llm_call(
                DISTILLATION_SYSTEM_PROMPT + "\n\n" + prompt
            )
        except Exception:
            return DistillResult(success=False)

        # 解析输出
        mem_match = re.search(r'\[MEMORY\]\s*\n(.*?)(?=\[DREAM\]|\Z)', response, re.DOTALL)
        dream_match = re.search(r'\[DREAM\]\s*\n(.*?)\Z', response, re.DOTALL)
        memory_content = mem_match.group(1).strip() if mem_match else ""
        dream_content = dream_match.group(1).strip() if dream_match else ""

        # 阶段 3: 写锁 → 覆写文件（与写入器互斥）
        with self.rwlock.write_lock(timeout=30.0):
            if memory_content:
                core_path.parent.mkdir(parents=True, exist_ok=True)
                core_path.write_text(memory_content, encoding="utf-8")
            if dream_content:
                dreams_dir = Path(self.config.memory_dir) / "dreams"
                dreams_dir.mkdir(parents=True, exist_ok=True)
                today = datetime.now().strftime("%Y-%m-%d")
                (dreams_dir / f"{today}.md").write_text(dream_content, encoding="utf-8")

        return DistillResult(
            core_content=memory_content,
            dream_content=dream_content,
            success=True,
        )

    def distill_async(self) -> threading.Thread:
        """异步蒸馏，不阻塞调用方。运行中重复调用会被跳过。"""
        if self._distill_running:
            return None

        def _run():
            try:
                self.distill()
            finally:
                self._distill_running = False

        self._distill_running = True
        t = threading.Thread(target=_run, daemon=True)
        t.start()
        return t
