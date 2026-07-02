"""Rollback 工具 — 供 LLM 调用以撤销文件变更。"""

from tools.base import BaseTool, ToolResult
from checkpoint.manager import rollback_file, rollback_all
from pydantic import BaseModel, Field


class RollbackArgs(BaseModel):
    file: str = Field(default="", description="要回滚的文件路径。留空则回滚所有文件。")
    all: bool = Field(default=False, description="设为 true 回滚所有本会话修改过的文件。")


class RollbackTool(BaseTool):
    name = "rollback"
    description = "撤销文件的上一次修改。指定 file 回滚单个文件，设 all=true 回滚所有文件。"
    args_schema = RollbackArgs
    risk_level: int = 2           # 本身是修改操作
    checkpointable: bool = False  # 回滚本身不需要再快照

    def execute(self, file: str = "", all: bool = False, **kwargs) -> ToolResult:
        if all:
            count, msgs = rollback_all()
            return ToolResult.success(f"回滚了 {count} 个文件\n" + "\n".join(msgs))
        if not file:
            return ToolResult.fail("请指定 file 或设置 all=true")
        ok, msg = rollback_file(file)
        return ToolResult.success(msg) if ok else ToolResult.fail(msg)
