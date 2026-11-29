"""E2E barge-in-thinking（spec §8.2）：LLM 流式输出中途注入新语音 →
无 audio 下发（旧轮一句未出即作废）；新轮正常完成。offline。"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.e2e.harness import (E2EFailure, Server, WsClient, audio_frames,
                                 check, utterance_pcm)

SCENARIO = "barge-in-thinking"
# 无标点长文：分句器全程不吐句，只有 final flush 才出句 → thinking 窗口最大化
REPLY = "这" * 120


async def run():
    with Server(llm_reply=REPLY) as srv:
        cli = await WsClient.connect(srv.ws_url)
        try:
            await cli.hello()
            await cli.send_pcm(utterance_pcm(1.0, 0.8))
            await cli.wait_event("input.transcript", 15)        # ASR 已回，LLM 刚进 thinking
            m0 = cli.mark()
            await cli.send_pcm(utterance_pcm(1.0, 0.8))   # thinking 中途注入新语音
            interrupt = await cli.wait_event("response.interrupt", 15)
            check(interrupt.get("source") == "vad", f"interrupt: {interrupt}")
            check(interrupt.get("gen") == 1, f"interrupt.gen: {interrupt}")

            # 关键断言：旧轮（gen=0）全程无 audio 下发
            gen0 = [h for h, _ in audio_frames(cli.events) if h["gen"] == 0]
            check(not gen0, f"旧轮应有零 audio 下发: {gen0}")
            # 旧轮作废、新轮被受理并落定（fake 固定文本第二轮命中 §6.3 去重闸，
            # 空转写回 listening 属设计内行为）
            await cli.wait_state("transcribing", 15)
            await cli.wait_state("listening", 15)
            errors = [it[1] for it in cli.events[m0:]
                      if it[0] == "event" and it[1].get("type") == "error"]
            check(not errors, f"出现 error 事件: {errors}")
            speaking = [it[1] for it in cli.events
                        if it[0] == "event" and it[1].get("type") == "session.state"
                        and it[1].get("v") == "speaking"]
            check(not speaking, f"全程不应进入 speaking: {speaking}")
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
