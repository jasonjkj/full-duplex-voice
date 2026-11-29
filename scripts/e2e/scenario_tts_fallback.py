"""E2E tts-fallback（spec §8.2）：fake 链主败兜成 →
audio 来自兜环（主环 fail:true，凡出音必为兜），事件链完整。offline。"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.e2e.harness import (MP3_PREFIX, E2EFailure, Server, WsClient,
                                 audio_frames, check, utterance_pcm)

SCENARIO = "tts-fallback"


async def run():
    providers = {"fake-bad": {"type": "fake", "fail": True},
                 "fake-good": {"type": "fake"}}
    with Server(tts_provider="fake-bad", tts_providers=providers) as srv:
        cli = await WsClient.connect(srv.ws_url)
        try:
            await cli.hello()
            await cli.send_pcm(utterance_pcm(1.0, 0.8))
            transcript = await cli.wait_event("input.transcript", 15)
            check(transcript.get("text") == "测试识别", f"transcript: {transcript}")
            await cli.wait_state("thinking", 15)
            await cli.wait_state("speaking", 15)
            done = await cli.wait_event("response.text.done", 15)
            check(done.get("text"), "done.text 为空")
            frames = audio_frames(cli.events)
            check(frames, "主败兜成应有音频下发")
            for h, payload in frames:
                check(payload.startswith(MP3_PREFIX), "兜环 payload 非 mp3 帧头")
        finally:
            await cli.close()

        # 主环 fail:true，凡出音必来自兜环；再以服务端日志佐证链序
        await asyncio.sleep(0.3)
        logs = "".join(srv.log_lines)
        check("fake-bad" in logs and "失败" in logs,
              f"服务端日志缺主环失败记录:\n{logs[-800:]}")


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
