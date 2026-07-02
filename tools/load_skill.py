from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult
import skills


class LoadSkillArgs(BaseModel):
    name: str = Field(description="Name of the skill to load")


class LoadSkillTool(BaseTool):
    name = "load_skill"
    description = "Load the full content of a skill by name."
    args_schema = LoadSkillArgs
    risk_level: int = 2

    def execute(self, name: str) -> ToolResult:
        try:
            content = skills.load_skill(name)
            return ToolResult.success(content)
        except Exception as e:
            return ToolResult.fail(f"Error: {e}")
