"""
消息清理器 —— 修复损坏的 tool_use / tool_result 配对。

提供两个可在 agent_stream.py 以及任何将消息转换为 OpenAI 格式
的机器人中复用的公共辅助函数：

1. sanitize_claude_messages(messages)
   操作内部的 Claude 格式消息列表（原地修改）。

2. drop_orphaned_tool_results_openai(messages)
   操作已转换的 OpenAI 格式消息列表，返回清理后的副本。
"""

from __future__ import annotations

from typing import Dict, List, Set

from common.log import logger

_SYNTH_TOOL_ERR = (
    "Error: Missing tool_result adjacent to tool_use (session repair). "
    "The conversation history was inconsistent; continue from here."
)


def _repair_tool_use_adjacency(messages: List[Dict]) -> int:
    """
    Anthropic 要求：在包含 tool_use 的 assistant 内容之后，下一条消息
    必须是包含每个 tool_use id 对应的 tool_result 的 user 消息（同一条 user 消息）。

    有效的历史记录在每个 assistant 消息处都满足此条件；循环仅在条件
    不满足时修改（持久化损坏、错误截断等）。
    """

    def _synth_block(tid: str) -> Dict:
        return {
            "type": "tool_result",
            "tool_use_id": tid,
            "content": _SYNTH_TOOL_ERR,
            "is_error": True,
        }

    repairs = 0
    i = 0
    while i < len(messages):
        msg = messages[i]
        if msg.get("role") != "assistant":
            i += 1
            continue

        content = msg.get("content", [])
        if not isinstance(content, list):
            i += 1
            continue

        required = [
            b.get("id")
            for b in content
            if isinstance(b, dict) and b.get("type") == "tool_use" and b.get("id")
        ]
        if not required:
            i += 1
            continue

        req_set = set(required)
        if i + 1 >= len(messages):
            messages.append({
                "role": "user",
                "content": [_synth_block(tid) for tid in required],
            })
            logger.warning(
                "⚠️ Appended synthetic tool_result after trailing assistant tool_use"
            )
            repairs += 1
            break

        nxt = messages[i + 1]
        if nxt.get("role") != "user":
            messages.insert(
                i + 1,
                {"role": "user", "content": [_synth_block(tid) for tid in required]},
            )
            logger.warning(
                "⚠️ Inserted synthetic tool_result user after tool_use "
                f"(next role={nxt.get('role')!r})"
            )
            repairs += 1
            i += 2
            continue

        nc = nxt.get("content", [])
        if not isinstance(nc, list):
            messages.insert(
                i + 1,
                {"role": "user", "content": [_synth_block(tid) for tid in required]},
            )
            repairs += 1
            i += 2
            continue

        present = {
            b.get("tool_use_id")
            for b in nc
            if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("tool_use_id")
        }
        if req_set <= present:
            i += 1
            continue

        missing = [tid for tid in required if tid not in present]
        nxt["content"] = [_synth_block(tid) for tid in missing] + nc
        logger.warning(
            "⚠️ Prepended synthetic tool_result for Anthropic adjacency "
            f"(missing_ids={missing})"
        )
        repairs += len(missing)
        i += 1

    return repairs


# ------------------------------------------------------------------ #
# Claude 格式清理器（由 agent_stream 使用）
# ------------------------------------------------------------------ #

def sanitize_claude_messages(messages: List[Dict]) -> int:
    """
    验证并修复 Claude 格式的消息列表，**原地修改**。

    处理的修复类型：
    - Anthropic 邻接性：assistant 的 tool_use 必须紧随其后有
      包含匹配 tool_result 块的 user 消息
    - 开头的孤立 tool_result user 消息
    - 列表中 tool_use_id 在前面的任何 assistant 消息中
      找不到匹配 tool_use 的 tool_result 块

    返回：移除次数加上邻接修复操作次数（插入/前置）。
    """
    if not messages:
        return 0

    removed = 0

    # 1. 邻接修复（Anthropic：tool_result 必须在下一条 user 消息中）
    adj_repairs = _repair_tool_use_adjacency(messages)

    # 2. 移除开头的孤立 tool_result user 消息
    while messages:
        first = messages[0]
        if first.get("role") != "user":
            break
        content = first.get("content", [])
        if isinstance(content, list) and _has_block_type(content, "tool_result") \
                and not _has_block_type(content, "text"):
            logger.warning("⚠️ 移除开头的孤立 tool_result user 消息")
            messages.pop(0)
            removed += 1
        else:
            break

    # 3. 迭代移除不匹配的 tool_use / tool_result 直至稳定。
    #    移除一条损坏的消息可能导致其他消息变为孤儿（例如，一条 assistant 消息
    #    同时包含匹配和不匹配的 tool_use —— 删除它会孤立之前匹配的 tool_result）。
    #    循环直到清理干净。
    for _ in range(5):
        use_ids: Set[str] = set()
        result_ids: Set[str] = set()
        for msg in messages:
            for block in (msg.get("content") or []):
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "tool_use" and block.get("id"):
                    use_ids.add(block["id"])
                elif block.get("type") == "tool_result" and block.get("tool_use_id"):
                    result_ids.add(block["tool_use_id"])

        bad_use = use_ids - result_ids
        bad_result = result_ids - use_ids
        if not bad_use and not bad_result:
            break

        pass_removed = 0
        i = 0
        while i < len(messages):
            msg = messages[i]
            role = msg.get("role")
            content = msg.get("content", [])
            if not isinstance(content, list):
                i += 1
                continue

            if role == "assistant" and bad_use and any(
                isinstance(b, dict) and b.get("type") == "tool_use"
                and b.get("id") in bad_use for b in content
            ):
                logger.warning(f"⚠️ 移除包含不匹配 tool_use 的 assistant 消息")
                messages.pop(i)
                pass_removed += 1
                continue

            if role == "user" and bad_result and _has_block_type(content, "tool_result"):
                has_bad = any(
                    isinstance(b, dict) and b.get("type") == "tool_result"
                    and b.get("tool_use_id") in bad_result for b in content
                )
                if has_bad:
                    if not _has_block_type(content, "text"):
                        logger.warning(f"⚠️ 移除包含不匹配 tool_result 的 user 消息")
                        messages.pop(i)
                        pass_removed += 1
                        continue
                    else:
                        before = len(content)
                        msg["content"] = [
                            b for b in content
                            if not (isinstance(b, dict) and b.get("type") == "tool_result"
                                    and b.get("tool_use_id") in bad_result)
                        ]
                        pass_removed += before - len(msg["content"])

            i += 1

        removed += pass_removed
        if pass_removed == 0:
            break

    # 4. 上述移除可能破坏邻接性；仅在移除了内容时重新运行修复。
    if removed:
        adj_repairs += _repair_tool_use_adjacency(messages)

    if removed:
        logger.info(f"🔧 消息验证：移除了 {removed} 条损坏的消息")
    if adj_repairs:
        logger.info(f"🔧 消息验证：邻接修复={adj_repairs}")
    return removed + adj_repairs


# ------------------------------------------------------------------ #
# OpenAI 格式清理器（由 minimax_bot、openai_compatible_bot 使用）
# ------------------------------------------------------------------ #

def drop_orphaned_tool_results_openai(messages: List[Dict]) -> List[Dict]:
    """
    返回 *messages*（OpenAI 格式）的一个副本，移除那些 ``tool_call_id``
    在前面的 assistant 消息中没有匹配的 ``tool_calls[].id`` 的
    ``role=tool`` 消息。
    """
    known_ids: Set[str] = set()
    cleaned: List[Dict] = []
    for msg in messages:
        if msg.get("role") == "assistant" and msg.get("tool_calls"):
            for tc in msg["tool_calls"]:
                tc_id = tc.get("id", "")
                if tc_id:
                    known_ids.add(tc_id)

        if msg.get("role") == "tool":
            ref_id = msg.get("tool_call_id", "")
            if ref_id and ref_id not in known_ids:
                logger.warning(
                    f"[MessageSanitizer] Dropping orphaned tool result "
                    f"(tool_call_id={ref_id} not in known ids)"
                )
                continue
        cleaned.append(msg)
    return cleaned


# ------------------------------------------------------------------ #
# 内部辅助函数
# ------------------------------------------------------------------ #

def _has_block_type(content: list, block_type: str) -> bool:
    return any(
        isinstance(b, dict) and b.get("type") == block_type
        for b in content
    )


def _extract_text_from_content(content) -> str:
    """从消息内容字段（字符串或块列表）中提取纯文本。"""
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        parts = [
            b.get("text", "")
            for b in content
            if isinstance(b, dict) and b.get("type") == "text"
        ]
        return "\n".join(p for p in parts if p).strip()
    return ""


def compress_turn_to_text_only(turn: Dict) -> Dict:
    """
    将完整轮次（含 tool_use/tool_result 链）压缩为轻量级的纯文本轮次，
    仅保留第一条用户文本和最后一条助手文本。

    这样做保留了对话上下文（用户问了什么以及助手得出了什么结论），
    同时去除了冗长的中间工具交互。

    返回一个新的包含 ``messages`` 列表的轮次字典；原始数据不会被修改。
    """
    user_text = ""
    last_assistant_text = ""

    for msg in turn["messages"]:
        role = msg.get("role")
        content = msg.get("content", [])

        if role == "user":
            if isinstance(content, list) and _has_block_type(content, "tool_result"):
                continue
            if not user_text:
                user_text = _extract_text_from_content(content)

        elif role == "assistant":
            text = _extract_text_from_content(content)
            if text:
                last_assistant_text = text

    compressed_messages = []
    if user_text:
        compressed_messages.append({
            "role": "user",
            "content": [{"type": "text", "text": user_text}]
        })
    if last_assistant_text:
        compressed_messages.append({
            "role": "assistant",
            "content": [{"type": "text", "text": last_assistant_text}]
        })

    return {"messages": compressed_messages}
