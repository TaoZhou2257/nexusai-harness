#!/usr/bin/env python3
"""审卫明判断记录检查器的回归测试。

用途：把「反例即回归」落到实处——正例必须过、反例必须挂，且必须挂在该挂的 V 编号上。
规则只是措辞时，改一次就可能悄悄失效；有反例，才有东西能证明它还在起作用。

用法：
    python scripts/selftest.py
返回：
    0 = 全部符合预期
    1 = 有案例与预期不符（检查器或案例需修）
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CHECKER = HERE / "check_judgment.py"
EXAMPLES = HERE.parent / "examples"

# (记录路径, 期望退出码, 输出中必须出现的片段)
CASES = [
    ("example-judgment.json", 0, []),
    ("example-no-norms.json", 0, []),
    ("negative/negative-01-historical.json", 1, []),
    (
        "negative/negative-02-schema-complete.json",
        1,
        ["[V1]", "[V2]", "[V4]", "[V5]", "[V6]", "[V7]", "[V10]", "[V11]", "[V12]"],
    ),
]


def main() -> int:
    failures = 0
    for rel, expect_code, expect_fragments in CASES:
        path = EXAMPLES / rel
        if not path.exists():
            print(f"MISSING {rel}：案例文件不存在")
            failures += 1
            continue

        proc = subprocess.run(
            [sys.executable, str(CHECKER), str(path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        out = (proc.stdout or "") + (proc.stderr or "")
        problems: list[str] = []

        if proc.returncode != expect_code:
            problems.append(f"退出码 {proc.returncode}，期望 {expect_code}")
        for fragment in expect_fragments:
            if fragment not in out:
                problems.append(f"输出中缺 {fragment}（该 V 条件未被执行）")

        if problems:
            failures += 1
            print(f"FAIL {rel}")
            for p in problems:
                print(f"     - {p}")
        else:
            print(f"OK   {rel}（exit={proc.returncode}）")

    print()
    if failures:
        print(f"{failures} 个案例与预期不符：先修检查器，或先改案例预期并写清理由。")
        return 1
    print("全部案例符合预期：正例通过、反例按其 V 编号失败。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
