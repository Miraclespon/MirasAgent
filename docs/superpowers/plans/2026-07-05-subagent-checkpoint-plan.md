# Subagent Checkpoint Snapshot System — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add CheckpointManager + RunState snapshot system that saves subagent execution state after every tool execution for crash recovery and auditing.

**Architecture:** New `subagents/state.py` (RunState dataclass) and `subagents/checkpoint.py` (CheckpointManager). Runner saves snapshots after each tool execution; dispatcher generates run_id and cleans up on completion. Snapshot files stored in `.checkpoints/subagents/sub_{run_id}.json` — isolated from existing file-rollback checkpoints.

**Tech Stack:** Python stdlib (json, pathlib, dataclasses, time)

---

### File Map

| File | Action | Responsibility |
|------|--------|----------------|
| `subagents/state.py` | Create | RunState dataclass |
| `subagents/checkpoint.py` | Create | CheckpointManager + singleton accessor |
| `subagents/events.py` | Modify | SubAgentState: add run_id, messages_json |
| `subagents/runner.py` | Modify | run(): add run_id param, save after each tool exec; resume(): continue save |
| `subagents/dispatcher.py` | Modify | dispatch(): pass run_id to runner; _run(): cleanup on normal exit |
| `test/test_subagent_checkpoint.py` | Create | Unit tests for CheckpointManager + RunState |

---

### Task 1: Create RunState dataclass

**Files:**
- Create: `E:\project\agent\miracle\subagents\state.py`

- [ ] **Step 1: Create state.py**

```python
"""子智能体执行状态快照数据模型。"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone


@dataclass
class RunState:
    """子 agent 一次执行的完整快照，可序列化为 JSON。

    每次工具执行后由 runner 覆盖写入 .checkpoints/subagents/。
    """

    run_id: str                          # 唯一标识，与 dispatch_id 一致
    spec_name: str                       # SubAgentSpec.name
    task_description: str                # 用户给的任务描述
    messages_json: str                   # 序列化后的消息历史
    turns_used: int = 0                  # 已消耗轮次
    tokens_used: int = 0                 # 已消耗 token 数（当前固定为 0，预留）
    tool_calls_done: list[str] = field(default_factory=list)  # ["bash:ls", "read:config.py"]
    pending_block: dict | None = None    # 当前被阻塞的工具信息，无暂停则为 None
    created_at: str = ""                 # ISO 格式时间戳
    updated_at: str = ""                 # ISO 格式时间戳

    def __post_init__(self):
        now = datetime.now(timezone.utc).isoformat()
        if not self.created_at:
            self.created_at = now
        if not self.updated_at:
            self.updated_at = now

    def touch(self) -> None:
        """更新 updated_at 时间戳。"""
        self.updated_at = datetime.now(timezone.utc).isoformat()
```

- [ ] **Step 2: Verify import**

```bash
cd E:/project/agent/miracle && python -c "from subagents.state import RunState; s = RunState(run_id='sub_abc', spec_name='test', task_description='do stuff', messages_json='[]'); print(s.run_id, s.created_at)"
```
Expected: prints `sub_abc` and an ISO timestamp

- [ ] **Step 3: Commit**

```bash
git add subagents/state.py
git commit -m "feat(subagent): add RunState dataclass for execution snapshots"
```

---

### Task 2: Create CheckpointManager

**Files:**
- Create: `E:\project\agent\miracle\subagents\checkpoint.py`

- [ ] **Step 1: Create checkpoint.py**

```python
"""子智能体执行状态 Checkpoint 管理。

存储路径: .checkpoints/subagents/sub_{run_id}.json (单文件覆盖)
与现有文件回滚 checkpoint (checkpoint/manager.py) 共享父目录但独立隔离。
"""

from __future__ import annotations

import json as _json
import time
from dataclasses import asdict
from pathlib import Path

from checkpoint.config import CHECKPOINT_DIR
from subagents.state import RunState

_SUBAGENT_CHECKPOINT_DIR = CHECKPOINT_DIR / "subagents"


class CheckpointManager:
    """子 agent 执行状态快照管理。"""

    def __init__(self) -> None:
        self._dir = _SUBAGENT_CHECKPOINT_DIR
        self._dir.mkdir(parents=True, exist_ok=True)

    def save(self, state: RunState) -> None:
        """覆盖写入 sub_{run_id}.json。"""
        state.touch()
        filepath = self._dir / f"{state.run_id}.json"
        filepath.write_text(
            _json.dumps(asdict(state), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def load(self, run_id: str) -> RunState | None:
        """加载快照，文件不存在返回 None。"""
        filepath = self._dir / f"{run_id}.json"
        if not filepath.exists():
            return None
        try:
            data = _json.loads(filepath.read_text(encoding="utf-8"))
            return RunState(**data)
        except Exception:
            return None

    def delete(self, run_id: str) -> None:
        """子 agent 正常结束后清理快照。"""
        filepath = self._dir / f"{run_id}.json"
        if filepath.exists():
            filepath.unlink()

    def list_pending(self) -> list[RunState]:
        """列出所有 pending_block 不为空的快照——供崩溃恢复。"""
        result: list[RunState] = []
        for f in self._dir.glob("sub_*.json"):
            try:
                data = _json.loads(f.read_text(encoding="utf-8"))
                state = RunState(**data)
                if state.pending_block is not None:
                    result.append(state)
            except Exception:
                pass
        return result

    def cleanup(self, max_age_hours: int = 24) -> int:
        """清理超过保留时间的旧快照，返回清理数量。"""
        cutoff = time.time() - max_age_hours * 3600
        removed = 0
        for f in self._dir.glob("sub_*.json"):
            try:
                if f.stat().st_mtime < cutoff:
                    f.unlink()
                    removed += 1
            except Exception:
                pass
        return removed


# 全局单例
_mgr: CheckpointManager | None = None


def get_checkpoint_manager() -> CheckpointManager:
    """获取 CheckpointManager 全局单例。"""
    global _mgr
    if _mgr is None:
        _mgr = CheckpointManager()
    return _mgr
```

- [ ] **Step 2: Verify import and basic operations**

```bash
cd E:/project/agent/miracle && python -c "
from subagents.checkpoint import get_checkpoint_manager
from subagents.state import RunState
mgr = get_checkpoint_manager()
s = RunState(run_id='sub_test', spec_name='test', task_description='hi', messages_json='[]')
mgr.save(s)
loaded = mgr.load('sub_test')
assert loaded is not None
assert loaded.run_id == 'sub_test'
mgr.delete('sub_test')
assert mgr.load('sub_test') is None
print('OK')
"
```
Expected: `OK`

- [ ] **Step 3: Commit**

```bash
git add subagents/checkpoint.py
git commit -m "feat(subagent): add CheckpointManager for subagent state snapshots"
```

---

### Task 3: Add run_id and messages_json to SubAgentState

**Files:**
- Modify: `E:\project\agent\miracle\subagents\events.py:24-39`

- [ ] **Step 1: Add two fields to SubAgentState**

Replace the SubAgentState dataclass (lines 24-39 of events.py):

```python
@dataclass
class SubAgentState:
    """暂停时的完整执行上下文，用于恢复。

    保存当前消息历史、待裁决的工具调用信息、已消耗轮次，
    resume() 据此从暂停点继续。
    """

    messages: list[dict]              # 暂停时的消息历史（含最后一条 assistant 消息）
    spec_name: str                    # SubAgentSpec.name，恢复时重新 lookup
    pending_block_id: str             # tool_use 块 ID
    pending_block_tool: str           # 工具名
    pending_block_args: dict          # 工具参数
    turns_used: int = 0               # 已消耗轮次
    event_id: str = ""                # 由 EventBus.emit() 回填
    run_id: str = ""                  # 关联的 dispatch_id
    messages_json: str = ""           # messages 的 JSON 序列化，emit() 前由 runner 填充
```

- [ ] **Step 2: Verify**

```bash
cd E:/project/agent/miracle && python -c "
from subagents.events import SubAgentState
s = SubAgentState(messages=[], spec_name='t', pending_block_id='b1', pending_block_tool='bash', pending_block_args={})
print(s.run_id, bool(s.messages_json))
"
```
Expected: ` False`

- [ ] **Step 3: Commit**

```bash
git add subagents/events.py
git commit -m "feat(subagent): add run_id and messages_json to SubAgentState"
```

---

### Task 4: Integrate checkpoint into runner.run() and runner.resume()

**Files:**
- Modify: `E:\project\agent\miracle\subagents\runner.py`

- [ ] **Step 1: Modify runner.run() — add run_id parameter + checkpoint saves**

Replace `async def run(self, spec, task_description)` signature (line 27) and add checkpoint logic.

**Change A — signature (line 27):**

```python
    async def run(self, spec: SubAgentSpec, task_description: str,
                  run_id: str = "") -> str:
```

**Change B — add run_id generation and checkpoint import at start of run() (after line 27):**

```python
        import uuid
        import json as _json

        from subagents.checkpoint import get_checkpoint_manager

        if not run_id:
            run_id = f"sub_{uuid.uuid4().hex[:6]}"

        mgr = get_checkpoint_manager()
        tool_calls_done: list[str] = []
```

**Change C — in the permissions block (lines 80-100), before `raise bus.emit()`:**

After line 93 (`turns_used=turn,`), add:

```python
                            run_id=run_id,
                            messages_json=_json.dumps(messages, default=str),
```

After line 93 (now after the new fields), before `raise bus.emit()`, add:

```python
                        mgr.save(RunState(
                            run_id=run_id,
                            spec_name=spec.name,
                            task_description=task_description,
                            messages_json=_json.dumps(messages, default=str),
                            turns_used=turn,
                            tool_calls_done=list(tool_calls_done),
                            pending_block={
                                "tool": block.name,
                                "args": dict(block.input),
                                "risk_level": tool_risk,
                                "max_risk": spec.max_risk,
                            },
                        ))
```

**Change D — in the tool execution block (after line 104, `result = handler.execute(...)`), add checkpoint save:**

After line 104 (`result = handler.execute(**block.input)`):

```python
                        tool_calls_done.append(
                            f"{block.name}:{str(dict(block.input))[:80]}"
                        )
                        mgr.save(RunState(
                            run_id=run_id,
                            spec_name=spec.name,
                            task_description=task_description,
                            messages_json=_json.dumps(messages, default=str),
                            turns_used=turn,
                            tool_calls_done=list(tool_calls_done),
                            pending_block=None,
                        ))
```

**Change E — add RunState import at top of file (line 10):**

After `from subagents.events import SubAgentState`, add:
```python
from subagents.state import RunState
```

- [ ] **Step 2: Modify runner.resume() — continue checkpoint saves after resume**

In `resume()` (lines 133-256), after executing the previously blocked tool (around line 189, after the tool_result injection), add checkpoint continuation:

After line 191 (`}]`), add:

```python
        import json as _json
        from subagents.checkpoint import get_checkpoint_manager

        mgr = get_checkpoint_manager()
        tool_calls_done: list[str] = []

        # 恢复后的第一个工具调用记录
        if approved and state.pending_block_tool:
            tool_calls_done.append(
                f"{state.pending_block_tool}:{str(state.pending_block_args)[:80]}"
            )
```

Then after each successful tool execution in the resume loop (around line 239), add:

```python
                    tool_calls_done.append(
                        f"{block.name}:{str(dict(block.input))[:80]}"
                    )
                    mgr.save(RunState(
                        run_id=state.run_id,
                        spec_name=spec.name,
                        task_description="(resumed)",
                        messages_json=_json.dumps(messages, default=str),
                        turns_used=state.turns_used + _turn + 1,
                        tool_calls_done=list(tool_calls_done),
                        pending_block=None,
                    ))
```

**Change F — at end of resume(), after returning final text, add cleanup:**

At the very end of resume() (before the final return on success), add:

```python
        # 正常完成，清理快照
        mgr.delete(state.run_id)
```

- [ ] **Step 3: Verify**

```bash
cd E:/project/agent/miracle && python -c "from subagents.runner import SubAgentRunner; print('OK')"
```
Expected: `OK`

- [ ] **Step 4: Commit**

```bash
git add subagents/runner.py
git commit -m "feat(subagent): integrate checkpoint save into runner run() and resume()"
```

---

### Task 5: Integrate checkpoint into dispatcher

**Files:**
- Modify: `E:\project\agent\miracle\subagents\dispatcher.py`

- [ ] **Step 1: Pass run_id from dispatch to runner.run()**

In `dispatch()` (line 28-29), modify the `asyncio.run()` call:

```python
    def _run():
        try:
            output = asyncio.run(runner.run(spec, description, run_id=dispatch_id))
```

- [ ] **Step 2: Add checkpoint cleanup on normal completion**

After line 31 (`_done[dispatch_id] = output`), add cleanup:

```python
                from subagents.checkpoint import get_checkpoint_manager
                get_checkpoint_manager().delete(dispatch_id)
```

- [ ] **Step 3: Add checkpoint cleanup on unexpected exception**

After line 53 (`_done[dispatch_id] = f"Subagent error: {e}"`), add:

```python
                from subagents.checkpoint import get_checkpoint_manager
                get_checkpoint_manager().delete(dispatch_id)
```

Note: Do NOT delete checkpoint on PauseExecution (line 32-51) — the snapshot is needed for resume.

- [ ] **Step 4: Verify**

```bash
cd E:/project/agent/miracle && python -c "from subagents.dispatcher import dispatch; print('OK')"
```
Expected: `OK`

- [ ] **Step 5: Commit**

```bash
git add subagents/dispatcher.py
git commit -m "feat(subagent): wire checkpoint cleanup into dispatcher"
```

---

### Task 6: Write unit tests

**Files:**
- Create: `E:\project\agent\miracle\test\test_subagent_checkpoint.py`

- [ ] **Step 1: Create test file**

```python
"""Unit tests for subagent checkpoint system: RunState + CheckpointManager."""

import time
from pathlib import Path

from subagents.state import RunState
from subagents.checkpoint import CheckpointManager


class TestRunState:
    def test_defaults(self):
        s = RunState(
            run_id="sub_abc", spec_name="test",
            task_description="do stuff", messages_json="[]",
        )
        assert s.run_id == "sub_abc"
        assert s.turns_used == 0
        assert s.tokens_used == 0
        assert s.tool_calls_done == []
        assert s.pending_block is None
        assert s.created_at != ""
        assert s.updated_at != ""

    def test_touch_updates_timestamp(self):
        s = RunState(
            run_id="sub_x", spec_name="t",
            task_description="d", messages_json="[]",
        )
        old = s.updated_at
        time.sleep(0.01)
        s.touch()
        assert s.updated_at != old


class TestCheckpointManager:
    def test_save_and_load(self, tmp_path: Path):
        mgr = CheckpointManager.__new__(CheckpointManager)
        mgr._dir = tmp_path

        state = RunState(
            run_id="sub_001", spec_name="coder",
            task_description="write tests", messages_json='[{"role":"user"}]',
            turns_used=3,
            tool_calls_done=["bash:pytest", "read:test.py"],
        )
        mgr.save(state)

        loaded = mgr.load("sub_001")
        assert loaded is not None
        assert loaded.run_id == "sub_001"
        assert loaded.spec_name == "coder"
        assert loaded.turns_used == 3
        assert len(loaded.tool_calls_done) == 2

    def test_load_missing(self, tmp_path: Path):
        mgr = CheckpointManager.__new__(CheckpointManager)
        mgr._dir = tmp_path
        assert mgr.load("nonexistent") is None

    def test_delete(self, tmp_path: Path):
        mgr = CheckpointManager.__new__(CheckpointManager)
        mgr._dir = tmp_path

        state = RunState(run_id="sub_del", spec_name="t",
                         task_description="d", messages_json="[]")
        mgr.save(state)
        assert mgr.load("sub_del") is not None

        mgr.delete("sub_del")
        assert mgr.load("sub_del") is None

    def test_list_pending(self, tmp_path: Path):
        mgr = CheckpointManager.__new__(CheckpointManager)
        mgr._dir = tmp_path

        # pending
        s1 = RunState(run_id="sub_p1", spec_name="t",
                      task_description="d", messages_json="[]",
                      pending_block={"tool": "bash"})
        mgr.save(s1)

        # completed
        s2 = RunState(run_id="sub_p2", spec_name="t",
                      task_description="d", messages_json="[]",
                      pending_block=None)
        mgr.save(s2)

        pending = mgr.list_pending()
        assert len(pending) == 1
        assert pending[0].run_id == "sub_p1"

    def test_cleanup(self, tmp_path: Path):
        mgr = CheckpointManager.__new__(CheckpointManager)
        mgr._dir = tmp_path

        state = RunState(run_id="sub_old", spec_name="t",
                         task_description="d", messages_json="[]")
        mgr.save(state)

        # 清理 max_age_hours=0（立即过期）
        removed = mgr.cleanup(max_age_hours=0)
        assert removed == 1
        assert mgr.load("sub_old") is None

    def test_save_overwrites(self, tmp_path: Path):
        mgr = CheckpointManager.__new__(CheckpointManager)
        mgr._dir = tmp_path

        s1 = RunState(run_id="sub_ov", spec_name="t",
                      task_description="first", messages_json="[]",
                      turns_used=1)
        mgr.save(s1)

        s2 = RunState(run_id="sub_ov", spec_name="t",
                      task_description="second", messages_json="[]",
                      turns_used=5)
        mgr.save(s2)

        loaded = mgr.load("sub_ov")
        assert loaded.turns_used == 5
        assert loaded.task_description == "second"
```

- [ ] **Step 2: Run tests**

```bash
cd E:/project/agent/miracle && python -m pytest test/test_subagent_checkpoint.py -v
```
Expected: 8 tests pass

- [ ] **Step 3: Commit**

```bash
git add test/test_subagent_checkpoint.py
git commit -m "test(subagent): add unit tests for checkpoint system"
```
