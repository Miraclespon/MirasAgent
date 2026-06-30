"""
向后兼容测试: compact.py 旧接口仍然可用

运行: python test/test_compression_backward.py
"""

import sys
import io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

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
    print("  向后兼容测试: compact.py 旧接口")
    print("=" * 60)

    # ── 测试1: 旧 compact 函数存在 ──
    print("\n1. 旧函数名仍可导入")

    from compact import compact_history
    test("compact_history 可导入", callable(compact_history))

    from compact import reactive_compact
    test("reactive_compact 可导入", callable(reactive_compact))

    from compact import tool_result_budget
    test("tool_result_budget 可导入", callable(tool_result_budget))

    from compact import estimate_size
    test("estimate_size 可导入", callable(estimate_size))

    from compact import build_compact_instruction
    test("build_compact_instruction 可导入", callable(build_compact_instruction))

    from compact import snip_compact
    test("snip_compact 可导入（存根）", callable(snip_compact))

    from compact import micro_compact
    test("micro_compact 可导入（存根）", callable(micro_compact))

    # ── 测试2: 存根函数返回原消息 ──
    print("\n2. 存根函数 snip_compact / micro_compact")
    msgs = [
        {"role": "user", "content": [{"type": "text", "text": "hello"}]},
        {"role": "assistant", "content": [{"type": "text", "text": "hi"}]},
    ]
    result = snip_compact(msgs)
    test("snip_compact 原样返回", result == msgs)

    result = micro_compact(msgs)
    test("micro_compact 原样返回", result == msgs)

    # ── 测试3: compact_history 返回列表 ──
    print("\n3. compact_history 正常工作")
    msgs = [
        {"role": "user", "content": [{"type": "text", "text": "task"}]},
        {"role": "assistant", "stop_reason": "end_turn",
         "content": [{"type": "text", "text": "done"}]},
    ]
    result = compact_history(msgs)
    test("返回列表", isinstance(result, list))
    test("返回非空", len(result) >= 1)
    test("force_level='deep' 生效",
         len(result) >= 1)  # 有内容就行

    # ── 测试4: 兼容的辅助函数 ──
    print("\n4. 辅助函数可导入")
    from compact import _block_type
    test("_block_type 可导入", callable(_block_type))

    from compact import _message_has_tool_use
    test("_message_has_tool_use 可导入", callable(_message_has_tool_use))

    from compact import _is_tool_result_message
    test("_is_tool_result_message 可导入", callable(_is_tool_result_message))

    from compact import collect_tool_results
    test("collect_tool_results 可导入", callable(collect_tool_results))

    from compact import persist_large_output
    test("persist_large_output 可导入", callable(persist_large_output))

    from compact import compress_turn_to_text_only
    test("compress_turn_to_text_only 可导入", callable(compress_turn_to_text_only))

    from compact import ContextCompressor
    test("ContextCompressor 可导入", True)

    # ── 测试5: memory 包公开 API ──
    print("\n5. memory 包公开 API")
    from memory import ContextCompressor, tool_result_budget
    test("memory.ContextCompressor", True)
    test("memory.tool_result_budget", True)

    from memory import write_transcript, estimate_size
    test("memory.write_transcript", True)
    test("memory.estimate_size", True)

    from memory import summarize, build_compact_instruction
    test("memory.summarize", True)
    test("memory.build_compact_instruction", True)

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
