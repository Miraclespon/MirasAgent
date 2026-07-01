"""
一键查看完整 system prompt 输出。

运行: python test/prompt_test.py
"""

import sys
import io

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

from prompt.prompt import get_system_prompt, update_context, get_builder


def main():
    print("=" * 60)
    print("  System Prompt Preview")
    print("=" * 60)

    # 1. 构建 context（模拟 agent_loop 中的 update_context 调用）
    ctx = update_context({'query': 'review this PR for bugs and performance issues'})

    # 2. 获取最终 prompt
    prompt = get_system_prompt(ctx)

    # 3. 输出
    print(prompt)

    # 4. 统计
    sections = [s for s in prompt.split('\n\n') if s.startswith('##')]
    print(f"\n{'=' * 60}")
    print(f"  {len(sections)} sections, {len(prompt)} chars")
    print(f"  Sections: {', '.join(s.split(chr(10))[0] for s in sections)}")
    print("=" * 60)


if __name__ == "__main__":
    main()
