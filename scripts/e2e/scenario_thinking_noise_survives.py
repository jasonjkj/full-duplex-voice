"""E2E thinking-noise-survives（台账 §八 病 2 修复回归）：THINKING 期注入
短促大能量噪声 burst（300ms < 500ms guard 确认窗）→ 轮次不被掐死：
无 interrupt、旧轮正常走完（audio gen=0 + done）。offline。"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.e2e.harness import (E2EFailure, Server, WsClient, audio_frames,
                                 check, noise_pcm, utterance_pcm)

SCENARIO = "thinking-noise-survives"
# 无标点长文：分句器全程不吐句，只有 final flush 才出句 → thinking 窗口最大化
REPLY = "这" * 120


async def run():
    with Server(llm_reply=REPLY) as srv:
        cli = await WsClient.connect(srv.ws_url)
        try:
            await cli.hello()
            await cli.send_pcm(utterance_pcm(1.0, 0.8))
            await cli.wait_event("input.transcript", 15)        # 进入 THINKING
            m0 = cli.mark()
            # 300ms 大能量噪声 burst（rms 远超 guard 阈值，但持续 < 500ms 确认窗）
            await cli.send_pcm(noise_pcm(0.3, amp=0.05))
            await cli.wait_event("response.text.done", 15)              # 旧轮应正常走完
            after = cli.events[m0:]
            interrupts = [it[1] for it in after
                          if it[0] == "event" and it[1].get("type") == "response.interrupt"]
            check(not interrupts, f"噪声 burst 不应掐死思考中的轮次: {interrupts}")
            gen0 = [h for h, _ in audio_frames(cli.events) if h["gen"] == 0]
            check(gen0, "旧轮应有 audio 下发（轮次存活）")
            errors = [it[1] for it in after
                      if it[0] == "event" and it[1].get("type") == "error"]
            check(not errors, f"出现 error 事件: {errors}")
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
