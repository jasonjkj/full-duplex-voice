"""E2E barge-in-speaking-negative（spec §8.2，双面测反面）：
播放期间注入纯静音/低噪 PCM → 不得产生 interrupt，旧轮正常完成。offline。"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.e2e.harness import (E2EFailure, Server, WsClient, audio_frames,
                                 check, noise_pcm, silence_pcm, utterance_pcm)

SCENARIO = "barge-in-speaking-negative"
REPLY = "。".join(f"这是第{i}句用来拉宽播放窗口的测试回复" for i in range(12)) + "。"


async def run():
    with Server(llm_reply=REPLY) as srv:
        cli = await WsClient.connect(srv.ws_url)
        try:
            await cli.hello()
            await cli.send_pcm(utterance_pcm(1.0, 0.8))
            await cli.wait_state("speaking", 15)          # 第一轮进入播放期
            m0 = cli.mark()
            # 注入 1.5s 纯静音 + 1.5s 低幅白噪（rms 远低于 barge_guard 阈值）
            await cli.send_pcm(silence_pcm(1.5) + noise_pcm(1.5, amp=0.002))
            done = await cli.wait_event("response.text.done", 20)       # 旧轮应不受扰完成
            check(done.get("gen") == 0, f"不应换 gen: {done}")
            check(done.get("text"), "done.text 为空")
            tail = cli.events[m0:]
            interrupts = [it[1] for it in tail
                          if it[0] == "event" and it[1].get("type") == "response.interrupt"]
            check(not interrupts, f"静音/低噪不得触发 interrupt: {interrupts}")
            new_transcripts = [it[1] for it in tail
                               if it[0] == "event"
                               and it[1].get("type") == "input.transcript"]
            check(not new_transcripts, f"静音/低噪不应产生新轮: {new_transcripts}")
            frames = audio_frames(tail)
            check(all(h["gen"] == 0 for h, _ in frames), "音频 gen 应全为旧轮 0")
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
