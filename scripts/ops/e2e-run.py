"""E2E 集中 runner（spec §8.2/§8.3）。

用法：
  python3 scripts/ops/e2e-run.py              # 只跑 offline 8 条
  python3 scripts/ops/e2e-run.py --online     # offline + online 全 10 条
  python3 scripts/ops/e2e-run.py --only <id>  # 跑单条（online 也可直接点名）

每条场景子进程执行，自带超时（offline 60s / online 120s），hang 住算 fail；
exit 0 且输出含 SKIP → 记 skip（缺 key 的 online 场景）。任一 fail → runner exit 1。
"""
from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
E2E_DIR = ROOT / "scripts" / "e2e"

# (id, 文件, offline?, 超时 s)
SCENARIOS: list[tuple[str, str, bool, int]] = [
    ("boot-health", "scenario_boot_health.py", True, 60),
    ("normal-turn", "scenario_normal_turn.py", True, 60),
    ("user-partial-first", "scenario_user_partial_first.py", True, 60),
    ("emotion-passthrough", "scenario_emotion_passthrough.py", True, 60),
    ("emotion-prompt", "scenario_emotion_prompt.py", True, 60),
    ("barge-in-speaking", "scenario_barge_in_speaking.py", True, 60),
    ("barge-in-speaking-negative", "scenario_barge_in_speaking_negative.py", True, 60),
    ("barge-keyword-ignored", "scenario_barge_keyword_ignored.py", True, 60),
    ("barge-in-thinking", "scenario_barge_in_thinking.py", True, 60),
    ("thinking-noise-survives", "scenario_thinking_noise_survives.py", True, 60),
    ("tts-timeout-fallback", "scenario_tts_timeout_fallback.py", True, 60),
    ("hallucination", "scenario_hallucination.py", True, 60),
    ("tts-fallback", "scenario_tts_fallback.py", True, 60),
    ("auth-fail-closed", "scenario_auth_fail_closed.py", True, 60),
    ("ark-smoke", "scenario_ark_smoke.py", False, 120),
]


def run_one(sid: str, fname: str, timeout: int) -> tuple[str, float, str]:
    """返回 (PASS|FAIL|SKIP, 耗时, 输出尾巴)。"""
    t0 = time.time()
    try:
        r = subprocess.run([sys.executable, str(E2E_DIR / fname)],
                           cwd=str(ROOT), capture_output=True, text=True,
                           timeout=timeout)
    except subprocess.TimeoutExpired as e:
        out = (e.stdout or "") + (e.stderr or "")
        return "FAIL", time.time() - t0, f"超时 hang（>{timeout}s）\n{out[-1500:]}"
    dt = time.time() - t0
    out = ((r.stdout or "") + (r.stderr or "")).strip()
    if r.returncode == 0 and "SKIP" in out:
        return "SKIP", dt, out
    if r.returncode == 0:
        return "PASS", dt, out
    return "FAIL", dt, out[-2000:]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="e2e-run.py")
    ap.add_argument("--online", action="store_true", help="连 online 场景一起跑")
    ap.add_argument("--only", metavar="ID", help="只跑指定场景 id")
    args = ap.parse_args(argv)

    only = args.only
    if only == "doubao-voice":       # registry §8.3 的仓级 id = 本仓全部场景
        only = None
    picked = []
    for sid, fname, offline, timeout in SCENARIOS:
        if only:
            if sid == only:
                picked.append((sid, fname, timeout))
        elif offline or args.online:
            picked.append((sid, fname, timeout))
    if only and not picked:
        print(f"未知场景 id: {args.only}（可选: "
              + ", ".join(s for s, *_ in SCENARIOS) + "）", file=sys.stderr)
        return 2

    results: list[tuple[str, str, float, str]] = []
    for sid, fname, timeout in picked:
        status, dt, out = run_one(sid, fname, timeout)
        results.append((sid, status, dt, out))
        line = out.splitlines()[0] if out else ""
        print(f"{status:4} {sid:32} {dt:6.1f}s  {line[:100]}", flush=True)
        if status == "FAIL" and out:
            print("      " + "\n      ".join(out.splitlines()[-12:]), flush=True)

    n = {s: sum(1 for _, st, *_ in results if st == s) for s in ("PASS", "FAIL", "SKIP")}
    print(f"\n== 汇总: {n['PASS']} passed / {n['FAIL']} failed / {n['SKIP']} skipped"
          f"（共 {len(results)} 条）==")
    return 1 if n["FAIL"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
