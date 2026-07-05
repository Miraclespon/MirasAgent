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

        # max_age_hours=0 means immediately expired.
        # Brief sleep ensures file mtime is strictly before cutoff on all OSes.
        time.sleep(0.01)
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
