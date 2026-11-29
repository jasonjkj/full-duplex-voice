"""E2E barge-keyword-ignored（v1.3 双面测反面）：
播放期间用户出声但没说关键词（咳嗽/响动级发言）→ 不得打断，旧轮照常播完。
对应实测事故：咳嗽一声 AI 就停。offline。
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.e2e.harness import (E2EFailure, Server, WsClient, audio_frames,
                                 check, utterance_pcm)

SCENARIO = "barge-keyword-ignored"
REPLY = "。".join(f"这是第{i}句用来拉宽播放窗口的测试回复" for i in range(12)) + "。"
NON_KEYWORD_TEXT = "咳咳"  # fake ASR 固定文本：不含关键词


async def run():
    with Server(llm_reply=REPLY, asr_text=NON_KEYWORD_TEXT) as srv:
        cli = await WsClient.connect(srv.ws_url)
        try:
            await cli.hello()
            await cli.send_pcm(utterance_pcm(1.0, 0.8))
            await cli.wait_state("speaking", 15)          # 第一轮进入播放期
            m0 = cli.mark()
            await cli.send_pcm(utterance_pcm(1.0, 0.8))  # 出声但非关键词
            done = await cli.wait_event("response.text.done", 20)      # 旧轮应不受扰完成
            check(done.get("gen") == 0, f"不应换 gen: {done}")
            tail = cli.events[m0:]
            interrupts = [it[1] for it in tail
                          if it[0] == "event" and it[1].get("type") == "response.interrupt"]
            check(not interrupts, f"非关键词语音不得打断: {interrupts}")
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
