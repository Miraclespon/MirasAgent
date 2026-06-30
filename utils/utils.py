

def execute_tool(block, TOOL_HANDLERS) -> str:
    """Execute a tool call block, return output."""
    handler = TOOL_HANDLERS.get(block.name)
    if handler:
        return handler.invoke(block.input)
    return f"Unknown tool: {block.name}"


def _escape_xml(text: str) -> str:
    """转义 XML 特殊字符（适用于元素文本和属性值）。"""
    return (text
            .replace('&', '&amp;')   # 必须最先替换
            .replace('<', '&lt;')
            .replace('>', '&gt;')
            .replace('"', '&quot;')
            .replace("'", '&apos;'))

def create_xml(tag, *args, **kwargs):
    """生成XML，支持纯文本、列表、字典等多种方式，所有文本内容都会安全转义。"""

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
            # 所有最终文本内容都通过 _escape_xml 转义
            return [f"<{key}>{_escape_xml(str(value))}</{key}>"]

    # 处理位置参数：视为文本内容
    if args:
        if len(args) == 1:
            return f"<{tag}>{_escape_xml(str(args[0]))}</{tag}>"
        else:
            parts = [f"<{tag}>"]
            for i, arg in enumerate(args):
                parts.append(f"<item{i + 1}>{_escape_xml(str(arg))}</item{i + 1}>")
            parts.append(f"</{tag}>")
            return ''.join(parts)

    # 特殊处理：kwargs 只有一个且值为字符串，生成 <tag>文本</tag>
    if len(kwargs) == 1:
        key, value = next(iter(kwargs.items()))
        if isinstance(value, str):
            return f"<{tag}>{_escape_xml(value)}</{tag}>"

    # 通用 kwargs 处理
    parts = [f"<{tag}>"]
    for key, value in kwargs.items():
        parts.extend(to_xml(key, value))
    parts.append(f"</{tag}>")
    return ''.join(parts)
