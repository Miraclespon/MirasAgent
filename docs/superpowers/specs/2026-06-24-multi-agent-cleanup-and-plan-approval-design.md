# Multi-Agent Cleanup & Plan Approval Protocol

## Overview

Clean up the multi-agent message lifecycle (mailbox deletion, pending_requests cleanup, Lead context injection) and add the plan_approval protocol as the second structured communication flow (after shutdown).

## Storage Cleanup

### Mailbox (.jsonl)

`read_inbox` deletes the file after reading (read + unlink). Messages are consumed once — the caller receives the list and is responsible for using it. No re-reading, no stale duplicates.

### pending_requests (in-memory dict)

After `resolve_request` successfully updates a request's status (APPROVED or REJECTED), the entry is removed from `pending_requests`:

```python
del bus.pending_requests[request_id]
```

This prevents the dict from growing unbounded across long sessions.

## Lead Context Injection

`lead_handle_messages` processes protocol messages and returns ALL messages. The caller in `main.py` takes the returned list and injects a compact summary into the Lead's LLM history.

Each message type produces one line of context:

| Message type | Injected text |
|---|---|
| `RESULT` | `[alice] Done.` |
| `MESSAGE` | `[alice] some text` |
| `SHUTDOWN_RESPONSE` (after resolve) | `[system] alice has shut down` |
| `PLAN_APPROVAL_REQUEST` | `[alice submitted a plan] refactor auth module` |
| `IDLE_NOTIFICATION` | `[system] alice is idle` |

## Plan Approval Protocol

### Flow

```
teammate                          lead
  │                                │
  ├─ submit_plan ────────────────→ │  PLAN_APPROVAL_REQUEST
  │                                ├─ register in pending_requests
  │                                ├─ inject to context: "[alice submitted a plan] ..."
  │                                ├─ LLM reviews
  │                                │
  │ ←─ review_plan ────────────────┤  PLAN_APPROVAL_RESPONSE (approve=True/False)
  │                                │
  ├─ inject approval/rejection      │
  ├─ proceed or rework              │
```

### New tool: submit_plan

Added to `tools.py` with `@tool("submit_plan")`. Sends `PLAN_APPROVAL_REQUEST` message to lead's inbox via BUS. Added to `_SUB_TOOL_NAMES` so teammates can use it.

### Existing tool: review_plan

Already exists in `tools.py`. Sends `PLAN_APPROVAL_RESPONSE` back to teammate. Registers pending_request entry before sending.

## File Changes

| File | Change |
|---|---|
| `mutil_agent.py:read_inbox` | Restore read+unlink (already done) |
| `mutil_agent.py:resolve_request` | `del pending_requests[request_id]` after status update |
| `mutil_agent.py:lead_handle_messages` | Build context summary from processed messages, inject |
| `mutil_agent.py:teammate_handle_message` | Handle `RESULT` type |
| `tools.py` | Add `submit_plan` tool |
| `config.py` | `_SUB_TOOL_NAMES` add `submit_plan` |
| `main.py` | Call `lead_handle_messages` for inbox injection (already done) |
