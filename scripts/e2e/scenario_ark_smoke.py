"""E2E ark-smoke（spec §8.2，online）：真 ark key 经 llm 域走一轮
文本进文本出 → 非空回复。缺 ARK_AGENTPLAN_API_KEY → SKIP(exit 0)。不起服务。"""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

SCENARIO = "ark-smoke"


async def run() -> str:
    from common import env
    import llm.bff as llm_bff

    env.load_env()
    if not os.environ.get("ARK_AGENTPLAN_API_KEY"):
        return ""
    cfg = env.load_config()
    eng = llm_bff.create(cfg["llm"])
    messages = eng.build_messages(
        [{"role": "user", "content": "用一句中文回答：一加一等于几？"}])
    parts = []
    try:
        async def _collect():
            async for piece in eng.stream(messages):
                parts.append(piece)
        await asyncio.wait_for(_collect(), 100)
    finally:
        await eng.close()
    return "".join(parts).strip()


def main() -> int:
    from common import env
    env.load_env()
    if not os.environ.get("ARK_AGENTPLAN_API_KEY"):
        print(f"[SKIP] {SCENARIO}: ARK_AGENTPLAN_API_KEY 未配置")
        return 0
    try:
        reply = asyncio.run(run())
    except Exception as e:
        print(f"[FAIL] {SCENARIO}: {type(e).__name__}: {e}")
        return 1
    if not reply:
        print(f"[FAIL] {SCENARIO}: ark 回复为空")
        return 1
    print(f"[PASS] {SCENARIO}: ark 回复 {reply[:40]!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
