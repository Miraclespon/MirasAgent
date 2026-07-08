"""Task management tools: create, list, get, claim, complete, release, update, delete."""

from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult
from utils.utils import create_xml
from task.models import TaskType
from task import (
    create_task, list_tasks, get_task, claim_task, complete_task,
    release_task, update_task, delete_task,
)


# ── CreateTask ──

class CreateTaskArgs(BaseModel):
    subject: str = Field(description="Task subject — short and clear")
    description: str = Field(default="", description="What needs to be done + acceptance criteria")
    type: str = Field(default="t", description="Task type: 't' (general), 'b' (bash), 'a' (agent)")
    blockedBy: list[str] = Field(
        default_factory=list,
        description="IDs of tasks that must complete before this one can start. "
                    "Use the EXACT IDs returned by previous create_task calls (e.g., 't1'). "
                    "NEVER invent IDs."
    )
    group_id: str | None = Field(
        default=None,
        description="Group ID to add this task to. Leave empty for a new group."
    )
    subagent_type: str | None = Field(
        default=None,
        description="由哪种子智能体自动执行，不填则由主智能体手动执行"
    )


class CreateTaskTool(BaseTool):
    name = "create_task"
    description = (
        "Create a new task in the DAG. Returns the task ID — capture it for blockedBy. "
        "Create tasks ONE at a time: create prerequisites first, then use their returned IDs "
        "for dependent tasks. Do NOT batch-create dependent tasks in one turn."
    )
    args_schema = CreateTaskArgs
    risk_level: int = 2

    def execute(
        self, subject: str, description: str = "",
        type: str = "t", blockedBy: list[str] | None = None,
        group_id: str | None = None,
        subagent_type: str | None = None,
    ) -> ToolResult:
        blockedBy = blockedBy or []
        try:
            task_type = TaskType(type)
        except ValueError:
            return ToolResult.fail(f"Invalid task type '{type}'. Must be one of: t, b, a")

        try:
            task = create_task(
                subject=subject,
                description=description,
                task_type=task_type,
                blockedBy=blockedBy,
                group_id=group_id,
                subagent_type=subagent_type,
            )
        except ValueError as e:
            return ToolResult.fail(str(e))

        deps = f" (blockedBy: {', '.join(blockedBy)})" if blockedBy else ""
        status_note = " [BLOCKED]" if task.status.value == "blocked" else ""
        print(f"  \033[34m[create] {task.id}: {task.subject}{deps}{status_note}\033[0m")

        text = create_xml(
            "Task",
            task_id=task.id,
            subject=task.subject,
            status=task.status.value,
            blockedBy=", ".join(task.blockedBy),
            group_id=task.group_id,
        )
        return ToolResult.success(f"Created Task:{text}")


# ── ListTasks ──

class ListTasksArgs(BaseModel):
    pass


class ListTasksTool(BaseTool):
    name = "list_tasks"
    description = "List all tasks with status, owner, and dependency arrows."
    args_schema = ListTasksArgs
    risk_level: int = 1

    def execute(self) -> ToolResult:
        tasks = list_tasks()
        if not tasks:
            return ToolResult.success("No tasks. Use create_task to add some.")
        lines = []
        for t in tasks:
            icon = {
                "pending": "○", "in_progress": "●",
                "blocked": "🔒", "completed": "✓",
            }.get(t.status.value, "?")
            deps = f" ← ({', '.join(t.blockedBy)})" if t.blockedBy else ""
            downstream = f" → ({', '.join(t.blocks)})" if t.blocks else ""
            owner = f" [{t.owner}]" if t.owner else ""
            lines.append(
                f"  {icon} {t.id}: {t.subject} [{t.status.value}]{owner}{deps}{downstream}"
            )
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
            return ToolResult.fail(f"Task {task_id} not found")


# ── ClaimTask ──

class ClaimTaskArgs(BaseModel):
    task_id: str = Field(description="The task ID to claim (must be in <Ready> section)")


class ClaimTaskTool(BaseTool):
    name = "claim_task"
    description = (
        "Claim a pending task from the <Ready> section. "
        "Only tasks in <Ready> are claimable — blocked or in-progress tasks will be rejected. "
        "Claim exactly ONE task at a time."
    )
    args_schema = ClaimTaskArgs
    risk_level: int = 2

    def execute(self, task_id: str) -> ToolResult:
        try:
            claim_task(task_id, owner="agent")
            return ToolResult.success(f"Claimed {task_id}")
        except (ValueError, FileNotFoundError) as e:
            return ToolResult.fail(str(e))


# ── CompleteTask ──

class CompleteTaskArgs(BaseModel):
    task_id: str = Field(description="The task ID to complete")


class CompleteTaskTool(BaseTool):
    name = "complete_task"
    description = (
        "Mark an in-progress task as completed. "
        "Automatically unblocks downstream tasks — they will appear in <Ready>."
    )
    args_schema = CompleteTaskArgs
    risk_level: int = 2

    def execute(self, task_id: str) -> ToolResult:
        try:
            msg = complete_task(task_id)
            tasks = list_tasks()
            lines = ["\n\033[33m## Current Tasks\033[0m"]
            icons = {
                "pending": " ",
                "in_progress": "\033[36m>\033[0m",
                "blocked": " ",
                "completed": "\033[32m✓\033[0m",
            }
            for t in tasks:
                icon = icons.get(t.status.value, "?")
                lines.append(f"  [{icon}] {t.id}: {t.subject}")
            print("".join(lines))
            return ToolResult.success(msg)
        except (FileNotFoundError, Exception) as e:
            return ToolResult.fail(str(e))


# ── ReleaseTask (NEW) ──

class ReleaseTaskArgs(BaseModel):
    task_id: str = Field(description="The task ID to release back to the pool")


class ReleaseTaskTool(BaseTool):
    name = "release_task"
    description = (
        "Release an in-progress task back to pending. "
        "Use when you cannot complete the current task and need to work on something else."
    )
    args_schema = ReleaseTaskArgs
    risk_level: int = 2

    def execute(self, task_id: str) -> ToolResult:
        try:
            release_task(task_id, owner="agent")
            return ToolResult.success(f"Released {task_id} back to pending")
        except (ValueError, FileNotFoundError) as e:
            return ToolResult.fail(str(e))


# ── UpdateTask (NEW) ──

class UpdateTaskArgs(BaseModel):
    task_id: str = Field(description="The task ID to update")
    subject: str | None = Field(default=None, description="New subject (optional)")
    description: str | None = Field(default=None, description="New description (optional)")
    blockedBy: list[str] | None = Field(
        default=None,
        description="New dependency list (optional). Replaces current blockedBy entirely."
    )
    subagent_type: str | None = Field(
        default=None,
        description="Sub-agent type to assign (optional). Set to delegate to a registered sub-agent."
    )


class UpdateTaskTool(BaseTool):
    name = "update_task"
    description = (
        "Update a pending or blocked task's subject, description, or dependencies. "
        "Cannot modify in-progress tasks (release first). "
        "Changing blockedBy triggers cycle detection."
    )
    args_schema = UpdateTaskArgs
    risk_level: int = 2

    def execute(
        self, task_id: str,
        subject: str | None = None,
        description: str | None = None,
        blockedBy: list[str] | None = None,
        subagent_type: str | None = None,
    ) -> ToolResult:
        try:
            task = update_task(
                task_id=task_id,
                subject=subject,
                description=description,
                blockedBy=blockedBy,
                subagent_type=subagent_type,
            )
            return ToolResult.success(
                f"Updated {task_id}: status={task.status.value}"
            )
        except (ValueError, FileNotFoundError) as e:
            return ToolResult.fail(str(e))


# ── DeleteTask (NEW) ──

class DeleteTaskArgs(BaseModel):
    task_id: str = Field(description="The task ID to delete (must be pending or blocked)")


class DeleteTaskTool(BaseTool):
    name = "delete_task"
    description = (
        "Delete a pending or blocked task. "
        "Removes the task and cleans up its references from other tasks' dependencies. "
        "Cannot delete in-progress tasks (release first)."
    )
    args_schema = DeleteTaskArgs
    risk_level: int = 2

    def execute(self, task_id: str) -> ToolResult:
        try:
            delete_task(task_id)
            return ToolResult.success(f"Deleted {task_id}")
        except (ValueError, FileNotFoundError) as e:
            return ToolResult.fail(str(e))
