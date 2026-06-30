"""
一键全跑所有压缩测试

运行: python test/test_compression_all.py
"""

import sys
import io
import subprocess
from pathlib import Path

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

TEST_DIR = Path(__file__).parent
PYTHON = r"D:\Anaconda3\envs\agent-miracle\python.exe"

TESTS = [
    "test.test_compression_l1",
    "test.test_compression_l2",
    "test.test_compression_l3",
    "test.test_compression_backward",
]

PASSED = []
FAILED = []


def main():
    print("=" * 60)
    print("  上下文压缩系统 — 全量测试")
    print("=" * 60)

    for test_module in TESTS:
        print(f"\n{'─' * 60}")
        print(f"  运行: {test_module}")
        print(f"{'─' * 60}")

        result = subprocess.run(
            [PYTHON, "-m", test_module],
            capture_output=True, text=True, encoding='utf-8', errors='replace',
            cwd=str(TEST_DIR.parent),
        )
        print(result.stdout)
        if result.stderr and "INFO" not in result.stderr:
            print(f"\033[90m{result.stderr[:300]}\033[0m")

        if "全部通过" in result.stdout:
            PASSED.append(test_module)
        elif "[FAIL]" in result.stdout:
            FAILED.append(test_module)
        else:
            FAILED.append(test_file)

    print(f"\n{'=' * 60}")
    print(f"  测试汇总")
    print(f"{'=' * 60}")
    for t in TESTS:
        if t in PASSED:
            print(f"  \033[32m[PASS]\033[0m {t}")
        elif t in FAILED:
            print(f"  \033[31m[FAIL]\033[0m {t}")
        else:
            print(f"  \033[33m[????]\033[0m {t}")

    total = len(PASSED) + len(FAILED)
    print(f"\n  {len(PASSED)}/{total} 通过", end="")
    if FAILED:
        print(f", \033[31m{len(FAILED)} 失败\033[0m")
    else:
        print(", \033[32m全部通过!\033[0m")
    print("=" * 60)


if __name__ == "__main__":
    main()
