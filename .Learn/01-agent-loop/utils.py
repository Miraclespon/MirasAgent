from anthropic.types.beta import messages


def execute_tool(block, TOOL_HANDLERS) -> str:
    """Execute a tool call block, return output."""
    handler = TOOL_HANDLERS.get(block.name)
    if handler:
        return handler.invoke(block.input)
    return f"Unknown tool: {block.name}"


def create_xml(tag, *args, **kwargs):
    """生成XML，支持纯文本、列表、字典等多种方式"""

    def to_xml(key, value):
        if isinstance(value, dict):
            parts = [f"<{key}>"]
            for sub_key, sub_value in value.items():
                parts.extend(to_xml(sub_key, sub_value))
            parts.append(f"</{key}>")
            return parts
        elif isinstance(value, (list, tuple)):
            parts = [f"<{key}>"]
            for i, item in enumerate(value):
                parts.extend(to_xml(f"i{i + 1}", item))
            parts.append(f"</{key}>")
            return parts
        else:
            safe_value = str(value).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')
            return [f"<{key}>{safe_value}</{key}>"]

    def escape_text(text):
        return str(text).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')

    # 如果有位置参数，作为文本内容
    if args:
        if len(args) == 1:
            # 单个参数，作为文本
            return f"<{tag}>{escape_text(args[0])}</{tag}>"
        else:
            # 多个参数，生成多个标签
            parts = [f"<{tag}>"]
            for i, arg in enumerate(args):
                parts.append(f"<item{i + 1}>{escape_text(arg)}</item{i + 1}>")
            parts.append(f"</{tag}>")
            return ''.join(parts)

    # 如果没有位置参数，但kwargs只有一个且为str
    if len(kwargs) == 1:
        key, value = next(iter(kwargs.items()))
        if isinstance(value, str):
            return f"<{tag}>{escape_text(value)}</{tag}>"

    # 否则按原来的方式处理kwargs
    parts = [f"<{tag}>"]
    for key, value in kwargs.items():
        parts.extend(to_xml(key, value))
    parts.append(f"</{tag}>")
    return ''.join(parts)
