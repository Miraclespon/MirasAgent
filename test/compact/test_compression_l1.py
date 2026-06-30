"""
L1 压缩测试: tool_result_budget — 单条消息的工具输出预算控制

运行: python test/test_compression_l1.py
"""

import sys
import io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

from memory.trimmer import tool_result_budget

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
    print("  L1 压缩测试: tool_result_budget")
    print("=" * 60)

    # ── 测试1: 空消息列表不崩溃 ──
    print("\n1. 空消息列表")
    result = tool_result_budget([])
    test("返回空列表", result == [], f"返回了 {result}")

    # ── 测试2: 非 user 消息不处理 ──
    print("\n2. 最后一条是 assistant 消息")
    msgs = [{"role": "assistant", "content": [{"type": "text", "text": "hello"}]}]
    result = tool_result_budget(msgs)
    test("原样返回", result == msgs, "消息被修改了")

    # ── 测试3: content 不是列表不处理 ──
    print("\n3. content 是字符串而非列表")
    msgs = [{"role": "user", "content": "plain string"}]
    result = tool_result_budget(msgs)
    test("原样返回", result == msgs, "消息被修改了")

    # ── 测试4: 没有 tool_result 不处理 ──
    print("\n4. user 消息但没有 tool_result")
    msgs = [{"role": "user", "content": [{"type": "text", "text": "hello"}]}]
    result = tool_result_budget(msgs)
    test("原样返回", result == msgs, "消息被修改了")

    # ── 测试5: 小输出不触发 ──
    print("\n5. tool_result 总和很小（不触发）")
    msgs = [{
        "role": "user",
        "content": [
            {"type": "tool_result", "tool_use_id": "t1", "content": "short output"},
            {"type": "tool_result", "tool_use_id": "t2", "content": "another short"},
        ]
    }]
    result = tool_result_budget(msgs)
    test("原样返回（4个 block 都在）",
         len(result[0]["content"]) == 2,
         f"block 数量: {len(result[0]['content'])}")

    # ── 测试6: 超大输出触发落盘 ──
    print("\n6. 超大 tool_result → 触发落盘")
    msgs = [{
        "role": "user",
        "content": [
            {"type": "tool_result", "tool_use_id": "big1",
             "content": "X" * 250_000},  # 250KB → 超过 200KB 预算
            {"type": "tool_result", "tool_use_id": "small1",
             "content": "short"},
        ]
    }]
    result = tool_result_budget(msgs)
    big_block = result[0]["content"][0]
    is_persisted = "<persisted-output>" in big_block["content"]
    has_preview = "Preview:" in big_block["content"]
    has_path = "Full output:" in big_block["content"]
    test("大输出被落盘为 <persisted-output>", is_persisted,
         f"内容前100字符: {big_block['content'][:100]}")
    test("包含预览文本", has_preview)
    test("包含文件路径", has_path)
    test("小输出不受影响",
         result[0]["content"][1]["content"] == "short",
         f"小输出变了: {result[0]['content'][1]['content']}")

    # ── 测试7: 小于落盘阈值的不处理 ──
    print("\n7. tool_result 小于 30KB 不落盘")
    msgs = [{
        "role": "user",
        "content": [
            {"type": "tool_result", "tool_use_id": "med1",
             "content": "X" * 25_000},  # 25KB < 30KB 落盘阈值
            {"type": "tool_result", "tool_use_id": "big1",
             "content": "Y" * 200_000},  # 200KB 超预算
        ]
    }]
    result = tool_result_budget(msgs)
    # 25KB 的应该保留原样，200KB 的应该落盘
    med_block = result[0]["content"][0]
    big_block = result[0]["content"][1]
    test("25KB 输出保留原样（< 30KB 落盘阈值）",
         "X" * 25_000 == med_block["content"],
         f"内容变了，前50字符: {str(med_block['content'])[:50]}")
    test("200KB 输出被落盘",
         "<persisted-output>" in big_block["content"],
         f"前50字符: {big_block['content'][:50]}")

    # ── 测试8: 多消息时只看最后一条 ──
    print("\n8. 多消息：只检查最后一条")
    msgs = [
        {"role": "user", "content": "first message"},
        {"role": "assistant", "content": "response"},
        {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "huge",
             "content": "Z" * 300_000}
        ]},
    ]
    result = tool_result_budget(msgs)
    test("前两条消息不变", result[0] == msgs[0] and result[1] == msgs[1])
    test("最后一条的 tool_result 被处理",
         "<persisted-output>" in result[2]["content"][0]["content"])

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
