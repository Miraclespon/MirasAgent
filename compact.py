import json
import time
from config import (
    TOOL_RESULTS_DIR, TRANSCRIPT_DIR, PERSIST_THRESHOLD,
    KEEP_RECENT, client, MODEL,
)

"""
每次进行压缩，顺序：
1. tool_result_budget（最轻量，每次请求前用）
    控制最新一条 user 消息里的所有 tool_result 总大小。
    1.1 统计最后一条 user 消息里所有 tool_result 的总大小。
    1.2 超过 200KB → 按大小排序，从最大的开始落盘到 .task_outputs/tool-results/，
    1.3 上下文里只留 <persisted-output> 标记 + 前 2000 字符预览。模型看到标记后知道完整内容在磁盘上，需要时可以重新读。

2. snip_compact
    消息数超过 50 条 → 保留头部 3 条（初始上下文）和尾部 47 条（当前工作），中间裁掉；唯一额外边界条件是，不能把 assistant(tool_use) 和后面的 user(tool_result) 拆开

3. micro_compact（长 tool_result 过多时）
    看所有历史消息，处理其的tool_result调用信息
    Agent 连续读了 10 个文件。第 1-7 次的完整内容还躺在上下文里，早就不需要了，但占着大量空间。
    只保留最近 3 条 tool_result 的完整内容，更旧的替换为一行占位符："[Earlier tool result compacted. Re-run if needed.]"

4. compact_history
    前三级都不需要 LLM 参与（纯字符串操作），这一级调用模型把整段对话压成摘要。先归档成 .transcripts/ 下的 JSONL，再生成摘要替换全部对话。
    reactive_compact 是 L3 的应急变体：当 API 返回 413（prompt_too_long）时触发，比普通 compact 更激进地只保留最近 5 条 + 摘要，然后重试。
"""


# 估算消息列表的大致体积，做粗粒度判断时够用。
def estimate_size(msgs): return len(str(msgs))


# 统一读取内容块的 type，兼容 dict 和 SDK 返回的对象。
def _block_type(block):
    return block.get("type") if isinstance(block, dict) else getattr(block, "type", None)


# 判断一条 assistant 消息里是否发起过工具调用。
def _message_has_tool_use(msg):
    if msg.get("role") != "assistant":
        return False
    content = msg.get("content")
    if not isinstance(content, list):
        return False
    return any(_block_type(block) == "tool_use" for block in content)


# 判断一条 user 消息里是否携带工具执行结果。
def _is_tool_result_message(msg):
    if msg.get("role") != "user":
        return False
    content = msg.get("content")
    if not isinstance(content, list):
        return False
    return any(
        isinstance(block, dict) and block.get("type") == "tool_result"
        for block in content
    )


# L1：消息过多时裁掉中间部分，只保留头尾。
def snip_compact(messages, max_messages=50):
    # 消息数量没超上限时，不做任何处理。
    if len(messages) <= max_messages:
        return messages

    # 固定保留前 3 条，其余容量全部留给尾部。
    keep_head, keep_tail = 3, max_messages - 3
    head_end, tail_start = keep_head, len(messages) - keep_tail

    # 如果头部边界前一条是 tool_use，就把紧随其后的 tool_result 一并保留。
    if head_end > 0 and _message_has_tool_use(messages[head_end - 1]):
        while head_end < len(messages) and _is_tool_result_message(messages[head_end]):
            head_end += 1

    # 如果尾部边界正好落在 tool_result 上，就把对应的 tool_use 也补进来。
    if (0 < tail_start < len(messages)
            and _is_tool_result_message(messages[tail_start])
            and _message_has_tool_use(messages[tail_start - 1])
    ):
        tail_start -= 1

    # 头尾已经重叠时，说明不能安全裁剪，直接返回原消息。
    if head_end >= tail_start:
        return messages

    # 用一条占位消息说明中间删掉了多少条历史。
    snipped = tail_start - head_end
    return messages[:head_end] + [
        {"role": "user", "content": f"[snipped {snipped} messages]"}
    ] + messages[tail_start:]


# 收集所有 tool_result 块，后续做细粒度压缩时会用到。
def collect_tool_results(messages):
    blocks = []
    for mi, msg in enumerate(messages):
        # tool_result 只会出现在 content 为列表的 user 消息里。
        if msg.get("role") != "user" or not isinstance(msg.get("content"), list):
            continue
        for bi, block in enumerate(msg["content"]):
            if isinstance(block, dict) and block.get("type") == "tool_result":
                blocks.append((mi, bi, block))
    return blocks


# L2:把较早的长 tool_result 替换成短占位文本。
def micro_compact(messages):
    tool_results = collect_tool_results(messages)

    # 最近 KEEP_RECENT 条工具结果保留原文。
    if len(tool_results) <= KEEP_RECENT:
        return messages

    for _, _, block in tool_results[:-KEEP_RECENT]:
        # 只有内容明显偏长时才压缩，避免改写本来就很短的输出。
        if len(block.get("content") or "") > 120:
            block["content"] = "[Earlier tool result compacted. Re-run if needed.]"
    return messages


# 超大工具输出写入磁盘，消息里只保留路径和预览。
def persist_large_output(tool_use_id, output):
    if len(output) <= PERSIST_THRESHOLD:
        return output

    TOOL_RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    path = TOOL_RESULTS_DIR / f"{tool_use_id}.txt"

    # 同一个 tool_use_id 只落盘一次，避免重复覆盖。
    if not path.exists():
        path.write_text(output, encoding='utf-8')

    return (
        f"<persisted-output>\n"
        f"Full output: {path}\n"
        f"Preview:\n{output[:2000]}\n"
        f"</persisted-output>"
    )


# L3:控制最后一条消息中的 tool_result 总体积，避免单次请求超出预算。
def tool_result_budget(messages, max_bytes=200_000):
    # 只检查最新一条 user 消息，因为它最容易导致当前请求超长。
    last = messages[-1] if messages else None
    if not last or last.get("role") != "user" or not isinstance(last.get("content"), list):
        return messages

    # 找出这条消息里的所有 tool_result 块。
    blocks = [
        (i, b)
        for i, b in enumerate(last["content"])
        if isinstance(b, dict) and b.get("type") == "tool_result"
    ]
    total = sum(len(str(b.get("content", ""))) for _, b in blocks)

    # 总长度没超阈值时不处理。
    if total <= max_bytes:
        return messages

    # 优先处理最大的输出，这样最容易把总体积压下来。
    ranked = sorted(blocks, key=lambda p: len(str(p[1].get("content", ""))), reverse=True)
    for _, block in ranked:
        if total <= max_bytes:
            break

        content = str(block.get("content", ""))

        # 小于持久化阈值的内容不值得落盘。
        if len(content) <= PERSIST_THRESHOLD:
            continue

        tid = block.get("tool_use_id", "unknown")
        block["content"] = persist_large_output(tid, content)
        total = sum(len(str(b.get("content", ""))) for _, b in blocks)

    return messages


# 把完整对话写成 jsonl 归档，后面做总结或排障时都能复用。
def write_transcript(messages):
    TRANSCRIPT_DIR.mkdir(parents=True, exist_ok=True)
    path = TRANSCRIPT_DIR / f"transcript_{int(time.time())}.jsonl"

    # 每行一条消息，既容易追加，也方便后续逐行读取。
    with path.open("w") as f:
        for msg in messages:
            f.write(json.dumps(msg, default=str) + "\n")

    return path


# L4:调用模型把整段历史压成一份可继续工作的摘要。
def summarize_history(messages):
    # 先转成 JSON 字符串，并限制长度，防止总结提示本身过长。
    conversation = json.dumps(messages, default=str)[:80000]
    prompt = (
            "Summarize this coding-agent conversation so work can continue.\n"
            "Preserve: 1. current goal, 2. key findings/decisions, 3. files read/changed, "
            "4. remaining work, 5. user constraints.\nBe compact but concrete.\n\n"
            + conversation
    )

    # 让模型返回一段紧凑总结，供后续轮次直接接着干活。
    response = client.messages.create(
        model=MODEL,
        messages=[{"role": "user", "content": prompt}],
        max_tokens=2000,
    )

    return "\n".join(
        getattr(block, "text", "")
        for block in response.content
        if getattr(block, "type", None) == "text"
    ).strip() or "(empty summary)"


# 主动压缩：先保存全文，再用摘要替换整个历史。
def compact_history(messages):
    # 保存全文
    transcript_path = write_transcript(messages)
    print(f"[transcript saved: {transcript_path}]")
    # 并生成摘要
    summary = summarize_history(messages)
    return [{"role": "user", "content": f"[Compacted]\n\n{summary}"}]


# 应急压缩：接口报错后保留摘要，再附带最近几条消息继续重试。
def reactive_compact(messages):
    # 生成摘要
    summary = summarize_history(messages)
    # 默认只保留最近 5 条，减少上下文压力。
    tail_start = max(0, len(messages) - 5)

    # 如果边界把 tool_use 和它的 tool_result 拆开了，就把边界前移一条。
    if (
            0 < tail_start < len(messages)
            and _is_tool_result_message(messages[tail_start])
            and _message_has_tool_use(messages[tail_start - 1])
    ):
        tail_start -= 1

    # 前面放摘要，后面拼接尾部消息，让模型既知道全局又知道最近状态。
    return [{"role": "user", "content": f"[Reactive compact]\n\n{summary}"}, *messages[tail_start:]]
