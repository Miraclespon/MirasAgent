# Multi-Agent Cleanup & Plan Approval Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Clean up the multi-agent message lifecycle (pending_requests deletion, context injection) and add the plan_approval protocol.

**Architecture:** `resolve_request` cleans up after itself; `lead_handle_messages` generates formatted context summaries per message type; a new `submit_plan` tool lets teammates submit plans to Lead; `teammate_handle_message` handles `RESULT`.

**Tech Stack:** Python 3.13, langchain_core `@tool`, attrs `@dataclass`, Anthropic API

---

### Task 1: `resolve_request` — 完成后清理 pending_requests

**Files:**
- Modify: `E:\project\agent\miracle\.Learn\01-agent-loop\mutil_agent.py:85-89`

- [ ] **Step 1: Add `del` after status update**

In `resolve_request`, after line 85 (`request.status = ...`) and before the print, add cleanup:

```python
    # 更新状态：approved 或 rejected
    request.status = InboxMsgStatus.APPROVED if approve else InboxMsgStatus.REJECTED
    del bus.pending_requests[request_id]
    icon = "✓" if approve else "✗"
```

The full `resolve_request` becomes:

```python
def resolve_request(bus: MessageBus, response_type: InboxMsgType, request_id: str, approve: bool) -> None:
    """通过 request_id 将响应关联到原始请求。
    由请求类型自动推导期望的响应类型。"""
    request = bus.pending_requests.get(request_id)
    if not request:
        print(f"  \033[31m[protocol] unknown request_id: {request_id}\033[0m")
        return
    # 由请求消息类型推导期望的响应类型
    expected = response_type_of(request.msg_type)
    if expected and response_type != expected:
        print(f"  \033[31m[protocol] type mismatch: expected {expected}, "
              f"got {response_type}\033[0m")
        return
    # 忽略重复响应
    if request.status != InboxMsgStatus.PENDING:
        print(f"  \033[33m[protocol] {request_id} already {request.status}, "
              f"ignoring duplicate\033[0m")
        return
    # 更新状态：approved 或 rejected
    request.status = InboxMsgStatus.APPROVED if approve else InboxMsgStatus.REJECTED
    del bus.pending_requests[request_id]
    icon = "✓" if approve else "✗"
    color = "32" if approve else "31"
    print(f"  \033[{color}m[protocol] {request.msg_type} {icon} "
          f"({request_id}: {request.status})\033[0m")
```

- [ ] **Step 2: Commit**

```bash
git add E:/project/agent/miracle/.Learn/01-agent-loop/mutil_agent.py
git commit -m "feat: resolve_request deletes pending_requests entry after resolution"
```

---

### Task 2: `lead_handle_messages` — 生成格式化上下文摘要

**Files:**
- Modify: `E:\project\agent\miracle\.Learn\01-agent-loop\mutil_agent.py:92-112`

- [ ] **Step 1: Rewrite `lead_handle_messages` to return formatted summary text**

Replace the current function with one that builds a context summary string per message type:

```python
def lead_handle_messages() -> list[str]:
    """Lead统一消费收件箱，路由协议消息，返回可注入上下文的摘要行列表。"""
    msgs = BUS.read_inbox("lead")
    lines: list[str] = []
    for msg in msgs:
        req_id = msg.metadata.request_id
        sender = msg.sender

        if msg.msg_type == InboxMsgType.RESULT:
            lines.append(f"[{sender}] {msg.content}")

        elif msg.msg_type == InboxMsgType.MESSAGE:
            lines.append(f"[{sender}] {msg.content}")

        elif not req_id:
            continue

        elif msg.msg_type == InboxMsgType.SHUTDOWN_RESPONSE:
            resolve_request(BUS, msg.msg_type, req_id, msg.metadata.approve)
            lines.append(f"[system] {sender} has shut down")

        elif msg.msg_type == InboxMsgType.PLAN_APPROVAL_REQUEST:
            BUS.pending_requests[req_id] = msg
            lines.append(f"[{sender} submitted a plan] {msg.content[:200]}")

        elif msg.msg_type == InboxMsgType.PERMISSION_REQUEST:
            BUS.pending_requests[req_id] = msg
            lines.append(f"[{sender} requested permission] {msg.content[:200]}")

        elif msg.msg_type == InboxMsgType.IDLE_NOTIFICATION:
            lines.append(f"[system] {sender} is idle")

    return lines
```

- [ ] **Step 2: Update `main.py` to use the new return format**

In `E:\project\agent\miracle\.Learn\01-agent-loop\main.py`, the inbox injection block (lines 163-170) currently expects `list[InboxMessage]` with `.sender` and `.content` attributes. Replace with:

```python
        # 检查收件箱：路由协议消息，注入摘要到 history
        inbox_lines = lead_handle_messages()
        if inbox_lines:
            history.append({"role": "user",
                            "content": "[Inbox]\n" + "\n".join(inbox_lines)})
            print(f"\n\033[33m[Inbox: {len(inbox_lines)} messages injected]\033[0m")
```

- [ ] **Step 3: Remove unused import**

Since `main.py` no longer directly uses `BUS` for inbox access, check if `BUS` is still needed. It's imported but only `lead_handle_messages` is used now. `BUS` may be used elsewhere. Check:

```
grep -n "BUS" main.py
```

If `BUS` only appears in the import and not elsewhere, change:
```python
from mutil_agent import BUS, lead_handle_messages
```
to:
```python
from mutil_agent import lead_handle_messages
```

- [ ] **Step 4: Commit**

```bash
git add E:/project/agent/miracle/.Learn/01-agent-loop/mutil_agent.py E:/project/agent/miracle/.Learn/01-agent-loop/main.py
git commit -m "feat: lead_handle_messages generates formatted context summary per message type"
```

---

### Task 3: `submit_plan` — 新增工具，让 teammate 提交计划给 Lead

**Files:**
- Modify: `E:\project\agent\miracle\.Learn\01-agent-loop\tools.py` — add new tool
- Modify: `E:\project\agent\miracle\.Learn\01-agent-loop\config.py:50` — add to `_SUB_TOOL_NAMES`

- [ ] **Step 1: Add `submit_plan` tool to `tools.py`**

Insert after the `check_inbox` tool (around line 295). Need to add `new_request_id` to the import from `mutil_agent`:

```python
@tool("submit_plan", description="Submit a plan to Lead for approval.")
def run_submit_plan(plan: str) -> str:
    """Submit a plan to the Lead for review and approval."""
    req_id = new_request_id()
    BUS.send("alice", "lead", plan, InboxMsgType.PLAN_APPROVAL_REQUEST,
             {"request_id": req_id})
    print(f"  \033[35m[protocol] plan_approval_request ({req_id})\033[0m")
    return f"Plan submitted (req: {req_id}). Waiting for Lead approval."
```

Note: `"alice"` should be the teammate's name. However, the tool doesn't know the teammate's name. Let `spawn_teammate_thread` capture the name in a closure or pass it through. The simplest approach: use `name` from the closure scope in `spawn_teammate_thread` — but `submit_plan` is defined in `tools.py`, not inside the teammate. 

The `run_submit_plan` tool is called in the teammate's context. The teammate's name is available in the system prompt. Let the teammate pass the name as the `from_agent` parameter. But `submit_plan` doesn't have that as an arg.

Simplest fix: infer the sender from the message direction. Since the teammate is always the one submitting, use the `active_teammates` dict or have the `run_submit_plan` take a `from_agent` parameter.

Actually, the cleanest approach: `BUS` route uses the `from_agent` = name of the teammate. The `submit_plan` tool is called by the teammate's LLM. We need the name. Options:

A. Add `from_agent: str` parameter to `run_submit_plan` — LLM fills it in
B. Use a thread-local variable set by `spawn_teammate_thread`
C. Store the name in the InboxMessage

Option A is simplest. Use the teammate name as a parameter:

```python
@tool("submit_plan", description="Submit a plan to Lead for approval. Provide your teammate name as from_agent.")
def run_submit_plan(from_agent: str, plan: str) -> str:
    req_id = new_request_id()
    BUS.send(from_agent, "lead", plan, InboxMsgType.PLAN_APPROVAL_REQUEST,
             {"request_id": req_id})
    print(f"  \033[35m[protocol] plan_approval_request ({req_id})\033[0m")
    return f"Plan submitted (req: {req_id}). Waiting for Lead approval."
```

This is clean. The LLM (teammate) knows its own name from the system prompt and passes it.

- [ ] **Step 2: Add to `_ALL_TOOLS`**

Add `run_submit_plan` to the `_ALL_TOOLS` list right after `run_request_plan`:

```python
    run_spawn_teammate, run_send_message, run_check_inbox,
    run_request_shutdown, run_request_plan, run_review_plan, run_submit_plan,
```

- [ ] **Step 3: Add to `_SUB_TOOL_NAMES` in `config.py`**

```python
_SUB_TOOL_NAMES = {"bash", "read_file", "write_file", "edit_file", "glob", "grep", "send_message", "submit_plan"}
```

- [ ] **Step 4: Commit**

```bash
git add E:/project/agent/miracle/.Learn/01-agent-loop/tools.py E:/project/agent/miracle/.Learn/01-agent-loop/config.py
git commit -m "feat: add submit_plan tool for teammate plan approval flow"
```

---

### Task 4: `teammate_handle_message` — 处理 `RESULT` 类型

**Files:**
- Modify: `E:\project\agent\miracle\.Learn\01-agent-loop\mutil_agent.py:115-134`

- [ ] **Step 1: Add `RESULT` handler**

The teammate currently handles `MESSAGE` but not `RESULT`. Add a `RESULT` handler (same behavior as `MESSAGE`):

```python
def teammate_handle_message(name: str, msg: InboxMessage, messages: list) -> bool:
    """处理收件箱中的一条消息，返回 True 表示队友应当停止循环。"""
    msg_type = msg.msg_type
    metadata = msg.metadata
    req_id = metadata.request_id

    if msg_type == InboxMsgType.SHUTDOWN_REQUEST:
        BUS.send(name, "lead", "Shutting down.", InboxMsgType.SHUTDOWN_RESPONSE,
                 metadata={"request_id": req_id})
        return True

    if msg_type == InboxMsgType.PLAN_APPROVAL_RESPONSE:
        text = "[Plan approved]" if metadata.approve else f"[Plan rejected] {msg.content}"
        messages.append({"role": "user", "content": text})

    if msg_type in (InboxMsgType.MESSAGE, InboxMsgType.RESULT):
        messages.append({"role": "user",
                         "content": f"<inbox>{json.dumps(msg.to_dict())}</inbox>"})

    return False
```

- [ ] **Step 2: Commit**

```bash
git add E:/project/agent/miracle/.Learn/01-agent-loop/mutil_agent.py
git commit -m "feat: teammate_handle_message handles RESULT type"
```

---

### Task 5: Wire `lead_handle_messages` into Lead's `agent_loop`

**Files:**
- Modify: `E:\project\agent\miracle\.Learn\01-agent-loop\main.py`

- [ ] **Step 1: Inject inbox at start of each agent_loop turn**

Currently inbox is checked in the outer `while` loop (between turns). To make protocol messages visible during multi-turn agent_loop, also check at the start of `agent_loop`:

In `agent_loop`, after the docstring/function entry, add inbox check:

```python
def agent_loop(messages: list, context: dict):
    reactive_retries = 0
    rounds_since_todo = 0
    todo_list_flag = False

    system = get_system_prompt(context)

    # 注入收件箱消息到本轮上下文
    inbox_lines = lead_handle_messages()
    if inbox_lines:
        messages.append({"role": "user",
                         "content": "[Inbox]\n" + "\n".join(inbox_lines)})

    while True:
        ...
```

This ensures protocol responses are visible even within a single `agent_loop` call (not just between user inputs).

- [ ] **Step 2: Commit**

```bash
git add E:/project/agent/miracle/.Learn/01-agent-loop/main.py
git commit -m "feat: inject inbox messages at start of each agent_loop turn"
```

---

### Task 6: Verify complete flow end-to-end

- [ ] **Step 1: Start the agent**

```bash
cd E:/project/agent/miracle/.Learn/01-agent-loop
conda run -n agent-miracle python main.py
```

- [ ] **Step 2: Spawn a teammate**

```
s10 >> spawn alice as a backend developer. Ask her to write a simple plan for refactoring auth, then submit it.
```

- [ ] **Step 3: Check that `submit_plan` is called and `PLAN_APPROVAL_REQUEST` appears in Lead's inbox**

Expected output: `[inbox] [alice submitted a plan] refactoring auth...` injected into context.

- [ ] **Step 4: Review the plan**

```
s10 >> review the plan from alice (req_XXXXXX) and approve it
```

- [ ] **Step 5: Check `resolve_review` processing**

Expected: `review_plan` sends `PLAN_APPROVAL_RESPONSE` to alice, `resolve_review` is NOT called on it (it goes to teammate's inbox).

- [ ] **Step 6: Request shutdown**

```
s10 >> ask alice to shut down
```

- [ ] **Step 7: Verify complete shutdown cycle**

Expected: `shutdown_request` → alice, `shutdown_response` → lead, `resolve_request` matches, lead context shows `[system] alice has shut down`.
