"""E2E tts-timeout-fallback（台账 §八 病 1 修复回归）：主环慢调用（5s）超
timeout_s(0.5s) → 自动落兜底环，音频仍快速下行（远快于慢环时长）；
服务日志记录「超时」降级路径。offline。"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.e2e.harness import (E2EFailure, Server, WsClient, audio_frames,
                                 check, utterance_pcm)

SCENARIO = "tts-timeout-fallback"


async def run():
    with Server(tts_provider="main",
                tts_providers={"main": {"type": "fake", "slow_s": 5, "timeout_s": 0.5},
                               "back": {"type": "fake"}}) as srv:
        cli = await WsClient.connect(srv.ws_url)
        try:
            await cli.hello()
            await cli.send_pcm(utterance_pcm(1.0, 0.8))
            await cli.wait_event("input.transcript", 15)
            t0 = time.time()
            await cli.wait_event("response.text.done", 15)
            elapsed = time.time() - t0
            frames = audio_frames(cli.events)
            check(frames, "超时降级后仍应有 audio 下行")
            check(elapsed < 3.0,
                  f"transcript→done 应远快于慢环 5s（实际 {elapsed:.2f}s）")
            await asyncio.sleep(0.2)  # 等服务日志落管
            check("超时" in srv._tail(50), f"日志应记录超时降级: {srv._tail(5)}")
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
