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
            "6. Do NOT end the turn while tasks remain incomplete"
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
        "1. When creating tasks, specify subagent_type to delegate to a sub-agent "
        "(see <available_subagents>). Tasks WITH subagent_type are AUTO-CLAIMED by the "
        "sub-agent pool — you MUST NOT claim them manually.\n"
        "2. Only claim tasks that have NO subagent_type (general tasks you handle yourself).\n"
        "3. View <Ready> — claim exactly ONE untyped task, complete it, then the next.\n"
        "4. Never claim more than one task at a time.\n"
        "5. If stuck on a task, call release_task(task_id) to return it to the pool.\n"
        "6. If you see <subagent_paused> in a tool result, the sub-agent is waiting for "
        "permission approval. YOU MUST WAIT for the user to confirm before calling "
        "resolve_event. Do NOT approve on your own.\n"
        "7. Update tasks with update_task. Delete with delete_task.\n"
        "8. Only call submit_result when ALL tasks are completed."
    )

    return "\n".join(sections)
