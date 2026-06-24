def execute_tool(block, TOOL_HANDLERS) -> str:
    """Execute a tool call block, return output."""
    handler = TOOL_HANDLERS.get(block.name)
    if handler:
        return handler.invoke(block.input)
    return f"Unknown tool: {block.name}"


def create_xml(tag, **kwargs):
    """生成紧凑XML，无多余空格和换行"""
    def to_xml(key, value):
        if isinstance(value, dict):
            parts = [f"<{key}>"]
            for sub_key, sub_value in value.items():
                parts.extend(to_xml(sub_key, sub_value))
            parts.append(f"</{key}>")
            return parts
        elif isinstance(value, (list, tuple)):
            parts = [f"<{key}>"]
            for item in value:
                parts.extend(to_xml("item", item))
            parts.append(f"</{key}>")
            return parts
        else:
            safe_value = str(value).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
            return [f"<{key}>{safe_value}</{key}>"]

    parts = [f"<{tag}>"]
    for key, value in kwargs.items():
        parts.extend(to_xml(key, value))
    parts.append(f"</{tag}>")

    return ''.join(parts)  # 直接拼接，无任何多余字符


