#!/usr/bin/env python3
"""Android 门禁报告校验（G5）。

**为什么需要它**：`./gradlew ... ; echo $?` 退出码 0 只能证明「命令没报错」，证明不了：
  - 测试真的跑了（`testOptions { unitTests.enabled = false }` / `--exclude-task` 都能让退出码 0 且 0 条测试）；
  - 测试真的过了（`ignoreFailures = true`、报告里有 failures 但退出码仍是 0）；
  - lint 真的跑过且 0 error（`lint { abortOnError = false }` 时退出码仍是 0）。

用法：
  android-report-check.py unit <test-results 目录> <tests_min>
  android-report-check.py lint <lint-results xml>

退出码：0 合格 / 1 不合格 / 2 报告缺失（任务没真正执行）
"""
from __future__ import annotations

import glob
import os
import sys
import xml.etree.ElementTree as ET


def _int(value: str | None) -> int:
    try:
        return int(value or 0)
    except ValueError:
        return 0


def check_unit(results_dir: str, tests_min: int) -> int:
    files = sorted(glob.glob(os.path.join(results_dir, "TEST-*.xml")))
    if not files:
        print(f"✗ 找不到 JVM 单测报告（{results_dir}/TEST-*.xml 为空）")
        print("  退出码 0 不代表跑过测试：确认 :app:testDebugUnitTest 没被禁用/exclude，且报告未被清走。")
        return 2
    tests = failures = errors = skipped = 0
    for path in files:
        try:
            root = ET.parse(path).getroot()
        except ET.ParseError as exc:
            print(f"✗ 单测报告无法解析：{path}（{exc}）")
            return 2
        # 顶层可能是 <testsuite>，也可能是 <testsuites> 包一层
        suites = [root] if root.tag == "testsuite" else root.findall(".//testsuite")
        for suite in suites:
            tests += _int(suite.get("tests"))
            failures += _int(suite.get("failures"))
            errors += _int(suite.get("errors"))
            skipped += _int(suite.get("skipped"))
    print(f"  JVM 单测：tests={tests} failures={failures} errors={errors} skipped={skipped}"
          f"（下限 {tests_min}）")
    if failures or errors:
        print(f"✗ JVM 单测报告不合格：failures={failures} errors={errors}（gradle 退出码为 0 也可能出现）")
        return 1
    if tests < tests_min:
        print(f"✗ JVM 单测条数低于下限：tests={tests} < tests_min={tests_min}")
        print("  若确实删了测试：同步下调 scripts/hooks/android-test-baseline.txt 并在提交信息写明原因。")
        return 1
    return 0


def check_lint(report: str) -> int:
    if not os.path.isfile(report):
        print(f"✗ 找不到 lint 报告（{report}）")
        print("  退出码 0 不代表 lint 跑过：确认 :app:lintDebug 没被禁用，且报告未被清走。")
        return 2
    try:
        root = ET.parse(report).getroot()
    except ET.ParseError as exc:
        print(f"✗ lint 报告无法解析：{report}（{exc}）")
        return 2
    issues = root.findall("issue")
    errors = [i for i in issues if (i.get("severity") or "").strip().lower() == "error"]
    print(f"  lint：issue 共 {len(issues)} 条，其中 Error {len(errors)} 条")
    if errors:
        print("✗ lint 报告不合格：存在 severity=Error（gradle 退出码为 0 也可能出现，"
              "如 lint { abortOnError = false }）")
        for issue in errors[:5]:
            print(f"    - {issue.get('id')}: {(issue.get('message') or '').strip()[:160]}")
        return 1
    return 0


def main(argv: list[str]) -> int:
    if len(argv) == 4 and argv[1] == "unit":
        try:
            tests_min = int(argv[3])
        except ValueError:
            print(f"✗ tests_min 不是整数：{argv[3]}")
            return 1
        return check_unit(argv[2], tests_min)
    if len(argv) == 3 and argv[1] == "lint":
        return check_lint(argv[2])
    print(__doc__.strip())
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
