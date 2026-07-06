"""/compact 命令 — 手动触发上下文压缩。"""


def run(messages: list) -> str:
    from compact import ContextCompressor

    if not messages:
        return "暂无上下文可压缩"
    c = ContextCompressor()
    messages[:] = c.compress(messages, force_level="deep")
    return "上下文已压缩"
