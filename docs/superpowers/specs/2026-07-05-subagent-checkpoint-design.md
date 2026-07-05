# 子智能体 Checkpoint 快照系统

## 概述

为子智能体添加 CheckpointManager + RunState 快照系统。在 runner.run() 的工具执行循环中，每次工具执行后自动保存执行状态快照，支持崩溃恢复和状态审计。与现有文件级 checkpoint 系统（`checkpoint/manager.py`）共享父目录但独立隔离。

## 一、存储路径

复用现有 `checkpoint/config.py` 的 `CHECKPOINT_DIR`，在其下新增 `subagents/` 子目录：

```
.checkpoints/
    subagents/
        sub_abc123.json    ← run_id 对应的单文件快照（覆盖写入）
        sub_def456.json
    E_project_agent_.../   ← 现有回滚 checkpoint（不受影响）
```

单文件覆盖策略：每个 run 一个 JSON 文件，每次保存覆盖上次内容。

## 二、数据模型

### RunState（新增，`subagents/state.py`）

```python
@dataclass
class RunState:
    """子 agent 一次执行的完整快照，可序列化为 JSON。"""
    run_id: str                    # 唯一标识，与 dispatch_id 一致
    spec_name: str                 # SubAgentSpec.name
    task_description: str          # 用户给的任务描述
    messages_json: str             # 序列化后的消息历史
    turns_used: int                # 已消耗轮次
    tokens_used: int               # 已消耗 token 数（粗略估算）
    tool_calls_done: list[str]     # 已完成工具调用 ["bash:ls", "read:config.py"]
    pending_block: dict | None     # 当前被阻塞的工具（暂停中），无暂停则为 None
    created_at: str                # ISO 格式时间戳
    updated_at: str                # ISO 格式时间戳
```

### SubAgentState 改造（`subagents/events.py` 现有类加字段）

在现有字段基础上新增两个字段：

```python
@dataclass
class SubAgentState:
    # 现有字段（不变）
    messages: list[dict]
    spec_name: str
    pending_block_id: str
    pending_block_tool: str
    pending_block_args: dict
    turns_used: int = 0
    event_id: str = ""
    # 新增字段
    run_id: str = ""               # 关联的 run_id（dispatch_id）
    messages_json: str = ""        # messages 的 JSON 序列化，emit() 之前由 runner 填充
```

`messages_json` 的序列化方式：`json.dumps(messages, default=str)` —— ContentBlock 对象通过 `default=str` 转为字符串兜底。

## 三、CheckpointManager（`subagents/checkpoint.py`）

```python
class CheckpointManager:
    """子 agent 执行状态快照管理。"""

    def __init__(self, checkpoint_dir: Path):
        self._dir = checkpoint_dir
        self._dir.mkdir(parents=True, exist_ok=True)

    def save(self, state: RunState) -> None:
        """覆盖写入 sub_{run_id}.json"""
        filepath = self._dir / f"{state.run_id}.json"
        filepath.write_text(
            json.dumps(dataclasses.asdict(state), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def load(self, run_id: str) -> RunState | None:
        """加载快照，文件不存在返回 None"""
        filepath = self._dir / f"{run_id}.json"
        if not filepath.exists():
            return None
        data = json.loads(filepath.read_text(encoding="utf-8"))
        return RunState(**data)

    def delete(self, run_id: str) -> None:
        """子 agent 正常结束后清理快照"""
        filepath = self._dir / f"{run_id}.json"
        if filepath.exists():
            filepath.unlink()

    def list_pending(self) -> list[RunState]:
        """列出所有 pending_block 不为空的快照——供崩溃恢复"""
        result = []
        for f in self._dir.glob("sub_*.json"):
            try:
                data = json.loads(f.read_text(encoding="utf-8"))
                state = RunState(**data)
                if state.pending_block is not None:
                    result.append(state)
            except Exception:
                pass
        return result

    def cleanup(self, max_age_hours: int = 24) -> int:
        """清理超过保留时间的旧快照，返回清理数量"""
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
```

全局单例：`get_checkpoint_manager() -> CheckpointManager`

## 四、集成点

### 4.1 runner.run() — 传入 run_id + 每次工具执行后 save

```python
async def run(self, spec: SubAgentSpec, task_description: str,
              run_id: str = "") -> str:
    if not run_id:
        run_id = f"sub_{uuid.uuid4().hex[:6]}"

    mgr = get_checkpoint_manager()

    # ── 工具执行循环中 ──
    for block in response.content:
        if block.type != "tool_use":
            continue

        # 权限检查 → 暂停
        if tool_risk > spec.max_risk:
            state = SubAgentState(
                messages=list(messages), spec_name=spec.name,
                pending_block_id=block.id, pending_block_tool=block.name,
                pending_block_args=dict(block.input),
                turns_used=turn, run_id=run_id,
                messages_json=json.dumps(messages, default=str),
            )
            # 保存快照（含 pending_block）
            mgr.save(RunState(
                run_id=run_id, spec_name=spec.name,
                task_description=task_description,
                messages_json=state.messages_json,
                turns_used=turn, tokens_used=0,
                tool_calls_done=[...], pending_block={...},
                created_at=..., updated_at=...,
            ))
            raise bus.emit("permission_required", payload, state)

        # 执行工具
        result = handler.execute(**block.input)
        tool_calls_done.append(f"{block.name}:{...}")

        # 每次工具执行后保存快照（无 pending_block）
        mgr.save(RunState(
            run_id=run_id, spec_name=spec.name,
            task_description=task_description,
            messages_json=json.dumps(messages, default=str),
            turns_used=turn, tokens_used=0,
            tool_calls_done=list(tool_calls_done),
            pending_block=None,
            created_at=..., updated_at=...,
        ))
```

### 4.2 runner.resume() — 恢复后继续 save

resume() 从 `state.run_id` 获取 run_id，恢复执行后在每个工具执行后继续调用 `mgr.save()`，正常结束时 `mgr.delete(run_id)`。

### 4.3 dispatcher — 入口生成 run_id + 出口清理

```python
def dispatch(spec, description, runner) -> str:
    dispatch_id = f"sub_{uuid.uuid4().hex[:6]}"

    def _run():
        try:
            output = asyncio.run(runner.run(spec, description, run_id=dispatch_id))
            # 正常完成 → 清理快照
            get_checkpoint_manager().delete(dispatch_id)
            ...
        except PauseExecution as pause:
            # 暂停 → 快照已由 runner.run() 保存，不删除
            ...
        except Exception as e:
            # 异常 → 保留快照供排查
            ...
```

### 4.4 崩溃恢复（留接口，不在此次实现）

`get_checkpoint_manager().list_pending()` 返回所有暂停中的快照。未来可在 `init_subagents()` 或 agent_loop 开始时检查并恢复。

## 五、涉及文件

| 文件 | 改动 |
|------|------|
| `subagents/state.py` | **新建** — RunState dataclass |
| `subagents/checkpoint.py` | **新建** — CheckpointManager + get_checkpoint_manager() |
| `subagents/events.py` | **修改** — SubAgentState 新增 run_id、messages_json |
| `subagents/runner.py` | **修改** — run() 加 run_id 参数 + 工具执行后 save；resume() 继续 save |
| `subagents/dispatcher.py` | **修改** — dispatch() 传 run_id；_run() 完成/异常时清理快照 |
