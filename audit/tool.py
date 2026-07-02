"""show_audit 工具 — 供 LLM 查阅审计日志。"""

from tools.base import BaseTool, ToolResult
from audit.logger import get_audit_entries
from pydantic import BaseModel, Field


class ShowAuditArgs(BaseModel):
    count: int = Field(default=20, description="返回最近多少条记录，默认 20")


class ShowAuditTool(BaseTool):
    name = "show_audit"
    description = "查看本会话最近的操作历史记录（审计日志）。调用 show_audit(count=20) 返回最近 20 条。"
    args_schema = ShowAuditArgs
    risk_level: int = 1  # 只读操作

    def execute(self, count: int = 20, **kwargs) -> ToolResult:
        entries = get_audit_entries(int(count))
        if not entries:
            return ToolResult.success("暂无审计记录")

        lines = []
        for e in entries:
            lines.append(f"[{e['time']}] {e['tool']} | {e['params']} | {e['status']}")
        return ToolResult.success("\n".join(lines))
