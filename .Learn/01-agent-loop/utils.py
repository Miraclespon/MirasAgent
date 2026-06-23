from tools import TOOL_HANDLERS


def execute_tool(block) -> str:
    """Execute a tool call block, return output."""
    handler = TOOL_HANDLERS.get(block.name)
    if handler:
        return handler.invoke(block.input)
    return f"Unknown tool: {block.name}"