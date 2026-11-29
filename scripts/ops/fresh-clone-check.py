#!/usr/bin/env python3
"""干净 clone 验收：别人从零拉仓库，能不能一路跑到「测试全绿 + 网页有产物」。

背景：复核意见 §5 第 2 问——「有没有在别人从零 clone 的路径上跑过一次？」。
本脚本把那条路径变成一条命令，任何一条失败就退出非 0，不再靠记忆守门。

步骤（每一步都打印实际命令与结果）：
  1. 临时 clone（`git clone --no-local`），不碰工作树
  2. 建 venv，按 `requirements.lock` 装依赖，跑 `pytest`
  3. `cd web && npm ci && npm run build && npm test`，再跑 `scripts/ops/check-web-build.py`
  4. 有 `ANDROID_HOME` + `JAVA_HOME` 时跑 Gradle JVM 单测 + lint（CI 用 `--skip-android` 并写明原因）

用法：
    python3 scripts/ops/fresh-clone-check.py                 # 全量（本机需 Android 工具链）
    python3 scripts/ops/fresh-clone-check.py --skip-android  # CI：跳过 Android 步骤
    python3 scripts/ops/fresh-clone-check.py --no-venv       # CI：用 CI 已装好的解释器
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def run(label: str, cmd: list[str], cwd: Path, env: dict[str, str] | None = None) -> None:
    print(f"\n→ {label}\n  $ {' '.join(cmd)}  (cwd={cwd})", flush=True)
    rc = subprocess.run(cmd, cwd=cwd, env=env).returncode
    if rc != 0:
        raise SystemExit(f"✗ {label} 失败（exit={rc}）")


def main() -> int:
    ap = argparse.ArgumentParser(description="干净 clone 全链路验收")
    ap.add_argument("--skip-android", action="store_true", help="跳过 Android（CI 无 SDK 时用）")
    ap.add_argument("--no-venv", action="store_true", help="不建 venv，直接用当前 python")
    ap.add_argument("--keep", action="store_true", help="保留临时 clone（排障用）")
    args = ap.parse_args()

    work = Path(tempfile.mkdtemp(prefix="zhiqiu-fresh-clone-"))
    repo = work / "repo"
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT,
                          capture_output=True, text=True, check=True).stdout.strip()
    print(f"临时 clone 目录：{work}\n基线 HEAD：{head}", flush=True)
    try:
        run("clone", ["git", "clone", "--no-local", "--quiet", str(ROOT), str(repo)], work)
        run("checkout 基线", ["git", "reset", "--quiet", "--hard", head], repo)

        py = sys.executable
        if not args.no_venv:
            run("建 venv", [py, "-m", "venv", str(repo / ".venv")], repo)
            py = str(repo / ".venv" / "bin" / "python")
        run("装依赖（requirements.lock）", [py, "-m", "pip", "install", "-q", "-r", "requirements.lock"], repo)
        run("pytest 全量", [py, "-m", "pytest", "-q"], repo)

        web = repo / "web"
        run("npm ci", ["npm", "ci"], web)
        run("npm run build", ["npm", "run", "build"], web)
        run("npm test", ["npm", "test"], web)
        run("网页产物校验", [py, "scripts/ops/check-web-build.py"], repo)

        java_home = os.environ.get("JAVA_HOME") or str(Path.home() / "toolchain/jdk17/Contents/Home")
        android_home = os.environ.get("ANDROID_HOME") or str(Path.home() / "toolchain/android-sdk")
        if args.skip_android:
            print("\n→ Android：按 --skip-android 跳过（CI 未预装 SDK，理由见 ci.yml 注释）", flush=True)
        elif not (Path(java_home, "bin/java").is_file() and Path(android_home).is_dir()):
            raise SystemExit(f"✗ 缺 Android 工具链（JAVA_HOME={java_home} / ANDROID_HOME={android_home}）；"
                             "本机验收请先 export，或显式 --skip-android")
        else:
            env = {**os.environ, "JAVA_HOME": java_home, "ANDROID_HOME": android_home}
            run("Gradle JVM 单测 + lint", ["./gradlew", "--offline", ":app:testDebugUnitTest", ":app:lintDebug"],
                repo / "android", env)

        print("\n✓ 干净 clone 验收通过", flush=True)
        return 0
    finally:
        if args.keep:
            print(f"（保留临时目录：{work}）")
        else:
            shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
