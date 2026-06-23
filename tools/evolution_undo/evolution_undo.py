"""进化回滚工具。

当用户要求撤销上一次自我进化时，允许主聊天代理回滚之前的自我进化。
回滚本身是从进化前拍摄的快照进行确定性文件恢复——模型仅提供
从对话中 [EVOLUTION] 记录读取的 backup_id。不涉及 LLM 驱动的重新编辑，
因此恢复永远不会使情况变得更糟。
"""

from agent.tools.base_tool import BaseTool, ToolResult


class EvolutionUndoTool(BaseTool):
    """将记忆/技能文件恢复到自我进化之前的状态。"""

    name: str = "evolution_undo"
    description: str = (
        "Undo a previous self-evolution (self-learning) by restoring the "
        "memory/skill files to their state before that learning. Use this when "
        "the user asks to undo / revert / roll back the last self-learning. "
        "Find the backup_id in the most recent [EVOLUTION] record in the "
        "conversation and pass it here."
    )
    params: dict = {
        "type": "object",
        "properties": {
            "backup_id": {
                "type": "string",
                "description": (
                    "The backup_id from the [EVOLUTION] record to restore "
                    "(e.g. '20260607-155551-850')."
                ),
            }
        },
        "required": ["backup_id"],
    }

    def execute(self, args: dict):
        backup_id = (args.get("backup_id") or "").strip()
        if not backup_id:
            return ToolResult.fail("Error: backup_id is required")
        try:
            from agent.memory.config import get_default_memory_config
            from agent.evolution.backup import restore_backup

            workspace_dir = get_default_memory_config().get_workspace()
            ok = restore_backup(workspace_dir, backup_id)
            if ok:
                return ToolResult.success(
                    f"Restored memory/skills to the state before evolution "
                    f"{backup_id}. The previous self-learning has been undone."
                )
            return ToolResult.fail(
                f"Could not find or restore backup {backup_id}. It may have "
                f"expired or already been rolled back."
            )
        except Exception as e:
            return ToolResult.fail(f"Error during undo: {e}")
