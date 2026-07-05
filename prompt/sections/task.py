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

        "### Creating tasks\n"
        "When creating a task, specify subagent_type=\"<name>\" to delegate to a "
        "registered sub-agent. The sub-agent pool will auto-claim such tasks.\n"
        "Do NOT mention sub-agent names in the description text — only the "
        "subagent_type parameter matters.\n\n"

        "### After creating tasks\n"
        "- Tasks WITH subagent_type set → they will be auto-claimed. "
        "Do NOT claim them. Move on to other work.\n"
        "- Tasks WITHOUT subagent_type → YOU must claim_task() "
        "and complete them yourself. Do not wait.\n"
        "- NEVER poll get_task() waiting for a task to complete. "
        "If you did not claim it, someone else will. If no one claims it, "
        "either claim it yourself or check if subagent_type is missing.\n\n"

        "### General rules\n"
        "3. Claim exactly one untyped task at a time.\n"
        "4. Complete it before claiming the next.\n"
        "5. If stuck, call release_task to return it to the pool.\n"
        "6. If you see <subagent_paused>, wait for user to confirm "
        "before calling resolve_event.\n"
        "7. Update tasks with update_task. Delete with delete_task.\n"
        "8. Only call submit_result when ALL tasks are completed."
    )

    return "\n".join(sections)
