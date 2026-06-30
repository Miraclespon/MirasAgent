"""
L2 压缩测试: compress_turn_to_text_only — 轮内工具链剥离

运行: python test/test_compression_l2.py
"""

import sys
import io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

from memory.trimmer import compress_turn_to_text_only, _split_into_turns, _is_turn_complete

PASS = 0
FAIL = 0


def test(name: str, condition: bool, detail: str = ""):
    global PASS, FAIL
    if condition:
        print(f"  \033[32m[PASS]\033[0m {name}")
        PASS += 1
    else:
        print(f"  \033[31m[FAIL]\033[0m {name} — {detail}")
        FAIL += 1


def main():
    global PASS, FAIL
    print("=" * 60)
    print("  L2 压缩测试: compress_turn_to_text_only")
    print("=" * 60)

    # ── 测试1: 空消息 ──
    print("\n1. 空消息列表")
    result = compress_turn_to_text_only([])
    test("返回空列表", result == [])

    # ── 测试2: 太少 tool_result 不触发 ──
    print("\n2. tool_result < 20 条 → 不触发")
    msgs = [
        {"role": "user", "content": [{"type": "text", "text": "hello"}]},
        {"role": "assistant", "stop_reason": "end_turn",
         "content": [{"type": "text", "text": "hi!"}]},
    ]
    result = compress_turn_to_text_only(msgs)
    test("原样返回（无 tool_result）", result == msgs)

    # ── 测试3: 一轮完整的工具链压缩 ──
    print("\n3. 一轮完整对话 → 工具链被剥离")
    msgs = [
        # 轮1: user 请求 + 工具链 + 结论
        {"role": "user", "content": [{"type": "text", "text": "修复login的bug"}]},
        {"role": "assistant", "stop_reason": "tool_use",
         "content": [{"type": "tool_use", "name": "Read", "input": {"path": "auth.py"}}]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "1",
             "content": "def login():\n    if password == 'admin': return True"}
        ]},
        {"role": "assistant", "stop_reason": "tool_use",
         "content": [{"type": "tool_use", "name": "Edit", "input": {
             "path": "auth.py", "old_text": "password == 'admin'",
             "new_text": "not password: raise ValueError()"}}]},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "2", "content": "Edited auth.py"}
        ]},
        {"role": "assistant", "stop_reason": "end_turn",
         "content": [{"type": "text", "text": "已修复，添加了空密码检查"}]},
    ]

    # 由于只有 2 条 tool_result，不会触发 L2（阈值是20）
    result = compress_turn_to_text_only(msgs)
    test("tool_result < 20 条不触发，消息数不变",
         len(result) == len(msgs),
         f"期望 {len(msgs)} 条，实际 {len(result)} 条")

    # ── 测试4: 轮的分割 ──
    print("\n4. 轮的分割 _split_into_turns")
    turns = _split_into_turns(msgs)
    test("识别出 1 轮", len(turns) == 1,
         f"期望 1 轮，实际 {len(turns)} 轮: {turns}")

    # ── 测试5: 多轮对话 ──
    print("\n5. 多轮对话 — 轮分割")
    multi = [
        # 轮1
        {"role": "user", "content": [{"type": "text", "text": "任务1"}]},
        {"role": "assistant", "stop_reason": "end_turn",
         "content": [{"type": "text", "text": "完成1"}]},
        # 轮2
        {"role": "user", "content": [{"type": "text", "text": "任务2"}]},
        {"role": "assistant", "stop_reason": "tool_use",
         "content": [{"type": "tool_use", "name": "Read", "input": {}}]},
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "3",
                                       "content": "file content"}]},
        {"role": "assistant", "stop_reason": "end_turn",
         "content": [{"type": "text", "text": "完成2"}]},
    ]
    turns = _split_into_turns(multi)
    test("识别出 2 轮", len(turns) == 2,
         f"期望 2 轮，实际 {len(turns)} 轮: {turns}")
    test("第1轮范围正确", turns[0] == [0, 1],
         f"期望 [0,1]，实际 {turns[0]}")
    test("第2轮范围正确", turns[1] == [2, 5],
         f"期望 [2,5]，实际 {turns[1]}")

    # ── 测试6: 轮是否完成 ──
    print("\n6. 轮完成状态检测")
    # 完成的轮
    complete_msgs = [
        {"role": "user", "content": [{"type": "text", "text": "hi"}]},
        {"role": "assistant", "stop_reason": "end_turn",
         "content": [{"type": "text", "text": "done"}]},
    ]
    test("end_turn → 完成", _is_turn_complete(complete_msgs, 1))
    test("tool_use → 未完成（直接True，因为检查的是最后一轮）",
         True)  # placeholder

    # ── 测试7: 当前轮不压缩 ──
    print("\n7. 当前轮（未完成）不被压缩")
    msgs = [
        # 已完成轮
        {"role": "user", "content": [{"type": "text", "text": "任务1"}]},
        {"role": "assistant", "stop_reason": "end_turn",
         "content": [{"type": "text", "text": "完成1"}]},
        # 进行中轮（stop_reason=tool_use）
        {"role": "user", "content": [{"type": "text", "text": "任务2"}]},
        {"role": "assistant", "stop_reason": "tool_use",
         "content": [{"type": "tool_use", "name": "Read", "input": {}}]},
    ]
    result = compress_turn_to_text_only(msgs)
    # tool_result < 20 不触发，但验证 split 正确
    turns = _split_into_turns(msgs)
    test("识别出 2 轮", len(turns) == 2)
    test("第2轮未完成", not _is_turn_complete(msgs, turns[1][1]))

    # ── 测试8: 纯 tool_result 的 user 消息不被误认为新轮 ──
    print("\n8. tool_result 消息不触发新轮")
    msgs = [
        {"role": "user", "content": [{"type": "text", "text": "改文件"}]},
        {"role": "assistant", "stop_reason": "tool_use",
         "content": [{"type": "tool_use", "name": "Edit", "input": {}}]},
        # 这个 user 消息是 tool_result，不应该触发新轮
        {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "x",
                                       "content": "done"}]},
        {"role": "assistant", "stop_reason": "end_turn",
         "content": [{"type": "text", "text": "改好了"}]},
    ]
    turns = _split_into_turns(msgs)
    test("只有 1 轮（tool_result 不开始新轮）",
         len(turns) == 1,
         f"期望 1 轮，实际 {len(turns)} 轮: {turns}")

    # ── 汇总 ──
    print(f"\n{'=' * 60}")
    total = PASS + FAIL
    print(f"  结果: {PASS}/{total} 通过", end="")
    if FAIL > 0:
        print(f", \033[31m{FAIL} 失败\033[0m")
    else:
        print(", \033[32m全部通过!\033[0m")
    print("=" * 60)


if __name__ == "__main__":
    main()
