"""Task board + execution protocol section. Injected into system prompt."""

from task import list_tasks, TaskStatus
from utils.utils import create_xml


def _build_task_xml(task) -> str:
    """Render a single task as XML for the task board."""
    parts = [
        create_xml("ID", task.id),
        create_xml("Subject", task.subject),
    ]
    if getattr(task, "subagent_type", None):
        parts.append(create_xml("SubagentType", task.subagent_type))
    if task.description:
        parts.append(create_xml("Description", task.description))
    if task.blockedBy:
        parts.append(create_xml("BlockedBy", blockedBy=", ".join(task.blockedBy)))
    if task.blocks:
        parts.append(create_xml("Blocks", blocks=", ".join(task.blocks)))
    if task.owner:
        parts.append(create_xml("Owner", task.owner))
    inner = "".join(parts)
    return f"<Task>\n{inner}</Task>"


def build(builder, query=None, **_kw) -> str:
    tasks = list_tasks()
    if not tasks:
        return (
            "## Task Board\n\n"
            "No tasks yet. If this request involves multiple steps, "
            "use create_task to break it down into 3-7 subtasks before executing.\n\n"
            "## Task Execution Protocol\n\n"
            "1. If the request is complex, first use create_task to decompose it into subtasks\n"
            "2. Create tasks ONE at a time: create prerequisites first, "
            "then use their returned IDs for dependent tasks\n"
            "3. View the <Ready> section below and claim exactly ONE task\n"
            "4. Complete it before claiming the next\n"
            "5. If a task cannot be finished, call release_task to return it to the pool\n"
            "6. Do NOT end the turn while tasks remain incomplete\n\n"
            "## Tool Usage Guidelines\n\n"
            "**Task System vs todo_write:**\n"
            "- Task system (create_task/claim_task/complete_task) is for structured task management with dependencies\n"
            "- todo_write is ONLY for lightweight scratch notes, NOT for tracking tasks\n"
            "- NEVER duplicate tasks between the two systems — if using Task system, do NOT also call todo_write"
        )

    ready = []
    blocked = []
    in_progress = []
    completed = []

    for t in tasks:
        if t.status == TaskStatus.PENDING:
            ready.append(t)
        elif t.status == TaskStatus.BLOCKED:
            blocked.append(t)
        elif t.status == TaskStatus.IN_PROGRESS:
            in_progress.append(t)
        elif t.status == TaskStatus.COMPLETED:
            completed.append(t)

    sections = []

    sections.append("## Task Board\n")

    # Ready (actionable)
    if ready:
        ready_xml = "".join(_build_task_xml(t) for t in ready)
        sections.append(f"<Ready>\n{ready_xml}</Ready>")
    else:
        no_ready = "(no tasks ready — blocked tasks will appear here when dependencies are met)"
        sections.append(f"<Ready>\n{no_ready}\n</Ready>")

    # Blocked
    if blocked:
        blocked_xml = "".join(_build_task_xml(t) for t in blocked)
        sections.append(f"<Blocked>\n{blocked_xml}</Blocked>")

    # In Progress
    if in_progress:
        prog_xml = "".join(_build_task_xml(t) for t in in_progress)
        sections.append(f"<InProgress>\n{prog_xml}</InProgress>")

    # Completed
    if completed:
        done_xml = "".join(_build_task_xml(t) for t in completed)
        sections.append(f"<Completed>\n{done_xml}</Completed>")

    # Execution protocol
    sections.append(
        "## Task Execution Protocol\n\n"
        "1. View the <Ready> section above — these are the tasks you can execute RIGHT NOW\n"
        "2. Choose exactly ONE task from <Ready> and call claim_task(task_id) to claim it\n"
        "3. Work on the claimed task using available tools, then call complete_task(task_id)\n"
        "4. After completing, the next ready task(s) will appear — claim the next one\n"
        "5. Never claim more than one task at a time\n"
        "6. If stuck on a task, call release_task(task_id) to return it to the pool\n"
        "7. If you need to change a task's description or dependencies, use update_task\n"
        "8. Delete unnecessary tasks with delete_task (only pending/blocked tasks can be deleted)\n"
        "9. Only call submit_result when ALL tasks are completed\n\n"
        "## Tool Usage Guidelines\n\n"
        "**Task System (create_task/claim_task/complete_task):**\n"
        "- Use for structured task management with dependencies and subagent delegation\n"
        "- Automatically tracks progress, unblocks downstream tasks, and enforces finish gate\n"
        "- Progress is automatically displayed to the user via `complete_task` output\n\n"
        "**todo_write:**\n"
        "- Use ONLY for lightweight, temporary scratch notes that don't need persistence\n"
        "- Examples: \"Let me check X first\", \"Remember to ask user about Y\"\n"
        "- NEVER use todo_write to duplicate tasks already tracked by the Task system\n"
        "- If you're using Task system, do NOT also call todo_write to show progress — it's redundant"
    )

    return "\n".join(sections)
