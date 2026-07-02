"""Multi-agent protocol tools."""

import time
from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult
from .config import _SUB_TOOL_NAMES
from protocol import InboxMessage, InboxMetadata, PendingRequest, InboxMsgType, InboxMsgStatus
from multi_agent import BUS, spawn_teammate_thread, new_request_id, list_teammates


# ── SpawnTeammate ──

class SpawnTeammateArgs(BaseModel):
    name: str = Field(description="Name for the new teammate agent")
    role: str = Field(description="Role description (e.g., 'code reviewer')")
    prompt: str = Field(description="Initial task prompt for the teammate")


class SpawnTeammateTool(BaseTool):
    name = "spawn_teammate"
    description = "[protocol] Spawn a teammate agent."
    args_schema = SpawnTeammateArgs
    risk_level: int = 3

    def execute(self, name: str, role: str, prompt: str) -> ToolResult:
        from .manager import ToolManager
        mgr = ToolManager()
        tool_names = _SUB_TOOL_NAMES
        schemas = [mgr.get_tool_schema(n) for n in tool_names if n in mgr.tool_classes]
        handlers = {n: mgr.create_tool(n) for n in tool_names if mgr.create_tool(n)}
        try:
            result = spawn_teammate_thread(name, role, prompt, schemas, handlers)
            return ToolResult.success(result)
        except Exception as e:
            return ToolResult.fail(f"Error: {e}")


# ── RequestShutdown ──

class RequestShutdownArgs(BaseModel):
    teammate: str = Field(description="Name of the teammate to shut down")


class RequestShutdownTool(BaseTool):
    name = "request_shutdown"
    description = "[protocol] Request a teammate to shut down."
    args_schema = RequestShutdownArgs
    risk_level: int = 3

    def execute(self, teammate: str) -> ToolResult:
        req_id = new_request_id()
        msg = InboxMessage(
            sender="lead", target=teammate,
            content="Please shut down gracefully.",
            msg_type=InboxMsgType.SHUTDOWN_REQUEST,
            metadata=InboxMetadata(request_id=req_id),
            ts=time.time(),
        )
        BUS.pending_requests[req_id] = PendingRequest(msg=msg)
        BUS.send_with_msg(msg)
        print(f"  \033[35m[protocol] shutdown_request -> {teammate} ({req_id})\033[0m")
        return ToolResult.success(f"Shutdown request sent to {teammate} (req: {req_id})")


# ── ListTeammates ──

class ListTeammatesArgs(BaseModel):
    pass


class ListTeammatesTool(BaseTool):
    name = "list_teammates"
    description = "[protocol] List all teammates."
    args_schema = ListTeammatesArgs
    risk_level: int = 1

    def execute(self) -> ToolResult:
        teammates = list_teammates()
        if not teammates:
            return ToolResult.success("No teammates.")
        return ToolResult.success("\n".join(f"  {t}" for t in teammates))


# ── SendMessage ──

class SendMessageArgs(BaseModel):
    to: str = Field(description="Recipient agent name")
    content: str = Field(description="Message text")


class SendMessageTool(BaseTool):
    name = "send_message"
    description = "[informal] Send a casual chat message. Never use this for protocol conversation."
    args_schema = SendMessageArgs
    risk_level: int = 2

    def execute(self, to: str, content: str) -> ToolResult:
        BUS.send("lead", to, content)
        return ToolResult.success(f"Sent to {to}")


# ── ReleaseRequest ──

class ReleaseRequestArgs(BaseModel):
    teammate: str = Field(description="Target teammate name")
    task: str = Field(description="Task description to delegate")


class ReleaseRequestTool(BaseTool):
    name = "release_request"
    description = "[protocol] Release a task or request a plan from a teammate. This is how you delegate."
    args_schema = ReleaseRequestArgs
    risk_level: int = 2

    def execute(self, teammate: str, task: str) -> ToolResult:
        BUS.send("lead", teammate, task, InboxMsgType.RELEASE_REQUEST)
        print(f"  \033[35m[protocol] release_request -> {teammate}\033[0m")
        return ToolResult.success(f"Task released to {teammate}")


# ── ReviewPlan ──

class ReviewPlanArgs(BaseModel):
    request_id: str = Field(description="The request ID from the plan notification (looks like 'req_123456')")
    approve: bool = Field(description="True to approve the plan, False to reject")
    feedback: str = Field(default="", description="Optional feedback for the teammate")


class ReviewPlanTool(BaseTool):
    name = "review_plan"
    description = "[protocol] REQUIRED when a plan arrives in inbox. Approve or reject a submitted plan by request_id."
    args_schema = ReviewPlanArgs
    risk_level: int = 2

    def execute(self, request_id: str, approve: bool, feedback: str = "") -> ToolResult:
        request = BUS.pending_requests.get(request_id)
        if not request:
            return ToolResult.fail(f"Request {request_id} not found")
        if request.status != InboxMsgStatus.PENDING:
            return ToolResult.fail(f"Request {request_id} already {request.status}")
        BUS.send("lead", request.msg.sender,
                 content=feedback,
                 msg_type=InboxMsgType.PLAN_APPROVAL_RESPONSE,
                 metadata={"request_id": request_id, "approve": approve})
        icon = "✓" if approve else "✗"
        print(f"  \033[32m[protocol] plan {icon} ({request_id})\033[0m")
        return ToolResult.success(f"Plan {'approved' if approve else 'rejected'} ({request_id})")


# ── SubmitPlan ──

class SubmitPlanArgs(BaseModel):
    from_agent: str = Field(description="Your agent name")
    plan: str = Field(description="The plan content to submit for review")


class SubmitPlanTool(BaseTool):
    name = "submit_plan"
    description = "[protocol] Submit a plan to the Lead for review and approval."
    args_schema = SubmitPlanArgs
    risk_level: int = 3

    def execute(self, from_agent: str, plan: str) -> ToolResult:
        req_id = new_request_id()
        m = InboxMessage(
            sender=from_agent, target="lead",
            content=plan,
            msg_type=InboxMsgType.PLAN_APPROVAL_REQUEST,
            metadata=InboxMetadata(request_id=req_id),
            ts=time.time(),
        )
        BUS.send_with_msg(m)
        BUS.pending_requests[req_id] = PendingRequest(msg=m, status=InboxMsgStatus.PENDING)
        print(f"  \033[35m[protocol] plan_approval_request ({req_id})\033[0m")
        return ToolResult.success(f"Plan submitted (req: {req_id}). Waiting for Lead approval.")


# ── SubmitResult ──

class SubmitResultArgs(BaseModel):
    from_agent: str = Field(description="Your agent name")
    summary: str = Field(description="Brief description of the task and outcome")
    content: str = Field(description="The actual result — files created, output produced, key findings, etc.")


class SubmitResultTool(BaseTool):
    name = "submit_result"
    description = "[protocol] Submit completed work results to Lead. Put the actual output in content, brief description in summary."
    args_schema = SubmitResultArgs
    risk_level: int = 3

    def execute(self, from_agent: str, summary: str, content: str) -> ToolResult:
        m = InboxMessage(
            sender=from_agent, target="lead",
            content=content,
            msg_type=InboxMsgType.RESULT,
            metadata=InboxMetadata(summary=summary),
            ts=time.time(),
        )
        BUS.send_with_msg(m)
        print(f"  \033[35m[protocol] result submitted by {from_agent}\033[0m")
        return ToolResult.success("Result submitted to Lead.")
