"""Task management tools: create, list, get, claim, complete."""

from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult
from utils.utils import create_xml
from task import create_task, list_tasks, get_task, claim_task, complete_task


# ── CreateTask ──

class CreateTaskArgs(BaseModel):
    subject: str = Field(description="Task subject")
    description: str = Field(default="", description="The description of task")
    blockedBy: list[str] = Field(
        default_factory=list,
        description="REAL task IDs from previous create_task returns (e.g., 'task_1782370574_0557'). NEVER invent IDs like 'task_1'."
    )


class CreateTaskTool(BaseTool):
    name = "create_task"
    description = "Create a new task. Returns the task ID — capture it for blockedBy. Create tasks ONE at a time: create prerequisites first, then use their returned IDs for dependent tasks. Do NOT batch-create dependent tasks in one turn."
    args_schema = CreateTaskArgs
    risk_level: int = 2

    def execute(self, subject: str, description: str = "", blockedBy: list[str] | None = None) -> ToolResult:
        blockedBy = blockedBy or []
        task = create_task(subject, description, blockedBy)
        deps = f" (blockedBy: {', '.join(blockedBy)})" if blockedBy else ""
        print(f"  \033[34m[create] {task.subject}{deps}\033[0m")
        text = create_xml("Task", task_id=task.id, subject=task.subject, blockedBy=task.blockedBy)
        return ToolResult.success(f"Created Task:{text}")


# ── ListTasks ──

class ListTasksArgs(BaseModel):
    pass


class ListTasksTool(BaseTool):
    name = "list_tasks"
    description = "List all tasks with status, owner, and dependencies."
    args_schema = ListTasksArgs
    risk_level: int = 1

    def execute(self) -> ToolResult:
        tasks = list_tasks()
        if not tasks:
            return ToolResult.success("No tasks. Use create_task to add some.")
        lines = []
        for t in tasks:
            icon = {"pending": "○", "in_progress": "●", "completed": "✓"}.get(t.status, "?")
            deps = f" (blockedBy: {', '.join(t.blockedBy)})" if t.blockedBy else ""
            owner = f" [{t.owner}]" if t.owner else ""
            lines.append(f"  {icon} {t.id}: {t.subject} [{t.status}]{owner}{deps}")
        return ToolResult.success("\n".join(lines))


# ── GetTask ──

class GetTaskArgs(BaseModel):
    task_id: str = Field(description="The task ID to look up")


class GetTaskTool(BaseTool):
    name = "get_task"
    description = "Get full details of a specific task by ID."
    args_schema = GetTaskArgs
    risk_level: int = 1

    def execute(self, task_id: str) -> ToolResult:
        try:
            return ToolResult.success(get_task(task_id))
        except FileNotFoundError:
            return ToolResult.fail(f"Error: Task {task_id} not found")


# ── ClaimTask ──

class ClaimTaskArgs(BaseModel):
    task_id: str = Field(description="The task ID to claim")


class ClaimTaskTool(BaseTool):
    name = "claim_task"
    description = "Claim a pending task. Sets owner, changes status to in_progress."
    args_schema = ClaimTaskArgs
    risk_level: int = 2

    def execute(self, task_id: str) -> ToolResult:
        try:
            claim_task(task_id, owner="agent")
            return ToolResult.success(f"Claimed {task_id}")
        except Exception as e:
            return ToolResult.fail(f"Error: {e}")


# ── CompleteTask ──

class CompleteTaskArgs(BaseModel):
    task_id: str = Field(description="The task ID to complete")


class CompleteTaskTool(BaseTool):
    name = "complete_task"
    description = "Complete an in-progress task. Reports unblocked downstream tasks."
    args_schema = CompleteTaskArgs
    risk_level: int = 2

    def execute(self, task_id: str) -> ToolResult:
        try:
            return ToolResult.success(complete_task(task_id))
        except Exception as e:
            return ToolResult.fail(f"Error: {e}")
