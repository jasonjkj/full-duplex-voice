"""E2E hallucination（spec §8.2）：1s 静音 + 1s 白噪不触发任何转写；
旧黑名单词（如「谢谢观看」）现在照常进 LLM（黑名单已删除）。offline。"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.e2e.harness import (E2EFailure, Server, WsClient, check,
                                 event_types, noise_pcm, silence_pcm,
                                 utterance_pcm)

SCENARIO = "hallucination"


async def run():
    # fake asr 固定返回一句旧黑名单套话；黑名单已删，它应原样进 LLM
    asr_extra = {"min_audio_s": 0.2, "min_chars": 1}
    with Server(asr_text="谢谢观看", asr_extra=asr_extra) as srv:
        cli = await WsClient.connect(srv.ws_url)
        try:
            await cli.hello()

            # A：纯静音 + 低噪 → VAD 不触发，无任何转写/轮次事件
            m0 = cli.mark()
            await cli.send_pcm(silence_pcm(1.0) + noise_pcm(1.0, amp=0.002))
            await asyncio.sleep(2.5)
            bad = [t for t in event_types(cli.events, m0)
                   if t in ("input.transcript", "thinking", "speaking", "response.text.done", "audio")]
            check(not bad, f"静音/白噪不应产生事件: {bad}")
            check(not any(it[0] == "audio" for it in cli.events[m0:]),
                  "静音/白噪不应有音频下行")

            # B：真实整句、ASR 文本是旧黑名单词 → 现在照常出 transcript 并进 LLM
            m1 = cli.mark()
            await cli.send_pcm(utterance_pcm(1.0, 0.8))
            await cli.wait_state("transcribing", 15)      # 进了识别
            await cli.wait_state("thinking", 15)          # 有非空文本 → 进 LLM
            await asyncio.sleep(0.5)
            types = event_types(cli.events, m1)
            # 「进 LLM」是 state 事件的值（{"type":"session.state","v":"thinking"}），不是独立 type
            states = [it[1].get("v") for it in cli.events[m1:]
                      if it[0] == "event" and isinstance(it[1], dict)
                      and it[1].get("type") == "session.state"]
            check("input.transcript" in types, f"旧黑名单词应正常出 transcript: {types}")
            check("thinking" in states, f"旧黑名单词应正常进 LLM: {types} states={states}")
        finally:
            await cli.close()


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
