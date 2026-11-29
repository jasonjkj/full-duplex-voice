"""E2E barge-in-speaking（spec §8.2，v1.3 keyword 模式）：
播放期间注入一句含「打断」的语音 → 整句判停后转写命中关键词 → interrupt gen+1；
interrupt 之后不得再有旧 gen 音频帧；会话存活。offline。

注：keyword 模式下打断判定发生在整句 end（~1.5s ASR），不再「一有声音就掐」。
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.e2e.harness import (E2EFailure, Server, WsClient, audio_frames,
                                 check, first_index, utterance_pcm)

SCENARIO = "barge-in-speaking"
# 多句长回复拉宽 speaking 窗口，保证注入落在播放期
REPLY = "。".join(f"这是第{i}句用来拉宽播放窗口的测试回复" for i in range(12)) + "。"
KEYWORD_TEXT = "打断，别读了"  # fake ASR 固定文本：命中关键词


async def run():
    with Server(llm_reply=REPLY, asr_text=KEYWORD_TEXT) as srv:
        cli = await WsClient.connect(srv.ws_url)
        try:
            await cli.hello()
            await cli.send_pcm(utterance_pcm(1.0, 0.8))
            await cli.wait_audio(15)                       # 第 1 句音频
            await cli.wait_audio(15)                       # 第 2 句音频（播放期间）
            m0 = cli.mark()
            await cli.send_pcm(utterance_pcm(1.0, 0.8))   # 注入「打断」语音
            interrupt = await cli.wait_event("response.interrupt", 15)
            check(str(interrupt.get("source", "")).startswith("keyword"),
                  f"interrupt.source 应为 keyword:*: {interrupt}")
            check(interrupt.get("gen") == 1,
                  f"interrupt.gen 应为旧 gen+1=1: {interrupt}")

            # 关键断言：interrupt 之后无任何旧 gen 音频帧
            i_interrupt = first_index(cli.events, "response.interrupt", m0)
            late = audio_frames(cli.events[i_interrupt + 1:])
            bad = [h for h, _ in late if h["gen"] < interrupt["gen"]]
            check(not bad, f"interrupt 后仍有旧 gen 音频帧: {bad}")
            old_gens = {h["gen"] for h, _ in audio_frames(cli.events[:m0])}
            check(old_gens == {0}, f"旧轮音频 gen: {old_gens}")

            await cli.send_ctl({"type": "ping", "ts": 1})  # 会话仍存活
            pong = await cli.wait_event("pong", 5)
            check(pong.get("ts") == 1, f"pong: {pong}")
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
