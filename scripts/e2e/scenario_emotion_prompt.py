"""E2E emotion-prompt（2026-11-07 决策第六节）：当轮情绪作为语气提示交给 LLM。

两面（同一套 fake llm/tts，只有 ASR 是否自带情绪标签不同）：

1. 缺省（无情绪）→ 日志里没有任何「情绪提示」注入行；
2. fake ASR 给 emotion=HAPPY → 日志出现「情绪提示 | 注入=是 … HAPPY」，
   而**正文仍由 fake LLM 决定**（done/transcript 与缺省完全一致，提示不泄漏给客户端）。

证明的是「提示确实进入了当轮 LLM 请求」，不代表真实模型的措辞变化（那取决于模型）。
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.e2e.harness import DEFAULT_REPLY, E2EFailure, Server, check
from scripts.e2e.scenario_emotion_passthrough import _run_turn, _wait_log

SCENARIO = "emotion-prompt"


def _has_line(srv: Server, needle: str) -> bool:
    return any(needle in ln for ln in srv.log_lines)


async def run():
    # 1) 缺省：没有情绪标签 → 不注入
    with Server() as base:
        tr1, done1, _types1, _frames1 = await _run_turn(base)
        check(tr1.get("text") == "测试识别", f"transcript.text: {tr1}")
        check(done1.get("text") == DEFAULT_REPLY, f"done.text: {done1.get('text')!r}")
        line1 = await _wait_log(base, "src=asr")
        check("emotion=None" in line1, f"缺省应记录 emotion=None: {line1.strip()!r}")
        check(not _has_line(base, "情绪提示"), "无情绪时不应注入提示")

    # 2) 有情绪：提示进入当轮请求，正文仍由 fake LLM 决定
    with Server(asr_extra={"emotion": "HAPPY"}) as emo:
        tr2, done2, _types2, _frames2 = await _run_turn(emo)
        check(tr2.get("text") == tr1.get("text"), "提示不得改写用户文本")
        check(done2.get("text") == DEFAULT_REPLY,
              f"正文应由 fake LLM 决定: {done2.get('text')!r}")
        line = await _wait_log(emo, "情绪提示 | 注入=是")
        check("HAPPY" in line, f"提示内容应含原生标签: {line.strip()!r}")
        check("置信度" not in line, f"缺分数时不得编造置信度: {line.strip()!r}")


def main() -> int:
    try:
        asyncio.run(asyncio.wait_for(run(), 55))
    except E2EFailure as e:
        print(f"[FAIL] {SCENARIO}: {e}")
        return 1
    except Exception as e:
        print(f"[FAIL] {SCENARIO}: {type(e).__name__}: {e}")
        return 1
    print(f"[PASS] {SCENARIO}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
