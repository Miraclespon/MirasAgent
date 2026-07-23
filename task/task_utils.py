from task import TaskStatus, Task

icon = {
    TaskStatus.PENDING: "○",
    TaskStatus.IN_PROGRESS: "●",
    TaskStatus.BLOCKED: "🔒",
}


def get_icon(t:Task):
    return icon.get(t.status,"?")