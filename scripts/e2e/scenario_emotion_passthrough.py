"""E2E emotion-passthrough（2026-11-07 情绪接入调研步：只透传，不判定）。

两面（同一套 fake llm/tts，只有 ASR 是否自带情绪标签不同）：

1. 缺省（fake ASR 不给情绪）→ 正常轮次完整：transcript → … → done，日志可见 emotion=None；
2. fake ASR 给 emotion=HAPPY / event=Speech → 文本、事件序、音频帧与缺省**逐字节一致**，
   日志可见 emotion=HAPPY。

证明情绪只在旁路被记录（会话记录 + 调试日志），正文/时序/音频路径零变化。
"""
from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.e2e.harness import (DEFAULT_REPLY, E2EFailure, Server, WsClient,
                                 audio_frames, check, event_types,
                                 utterance_pcm)

SCENARIO = "emotion-passthrough"


async def _connect(srv: Server) -> WsClient:
    """按现行鉴权口径连 WS：`Server.ws_url` 内部走 `/api/ws-ticket` 换票。"""
    return await WsClient.connect(srv.ws_url)


async def _run_turn(srv: Server):
    """跑一句完整的话，返回 (transcript, done, 事件类型序列, 音频帧)。"""
    cli = await _connect(srv)
    try:
        await cli.hello()
        mark = cli.mark()
        await cli.send_pcm(utterance_pcm(1.0, 0.8))
        transcript = await cli.wait_event("input.transcript", 15)
        done = await cli.wait_event("response.text.done", 15)
        await asyncio.sleep(0.2)  # 等 state(listening) 等尾帧落地
        return (transcript, done, event_types(cli.events, mark),
                audio_frames(cli.events, mark))
    finally:
        await cli.close()


async def _wait_log(srv: Server, needle: str, timeout: float = 5.0) -> str:
    """等本轮那行判定点日志（`src=asr` 只在本轮出现）。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        line = next((ln for ln in srv.log_lines if needle in ln), "")
        if line:
            return line
        await asyncio.sleep(0.05)
    raise E2EFailure(f"{timeout}s 内未见日志 {needle!r}；末尾:"
                     + "".join(srv.log_lines[-8:]))


async def run():
    # 1) 缺省：没有情绪标签
    with Server() as base:
        tr1, done1, types1, frames1 = await _run_turn(base)
        check(tr1.get("text") == "测试识别", f"transcript.text: {tr1}")
        check(done1.get("text") == DEFAULT_REPLY, f"done.text: {done1.get('text')!r}")
        check(frames1, "缺省轮次未收到下行音频")
        line1 = await _wait_log(base, "src=asr")
        check("emotion=None" in line1, f"缺省应记录 emotion=None: {line1.strip()!r}")

    # 2) 模型自带情绪：除日志外，一切必须与缺省完全一致
    with Server(asr_extra={"emotion": "HAPPY", "event": "Speech"}) as emo:
        tr2, done2, types2, frames2 = await _run_turn(emo)
        check(tr2.get("text") == tr1.get("text"),
              f"正文被情绪影响: {tr1.get('text')!r} -> {tr2.get('text')!r}")
        check(done2.get("text") == done1.get("text"),
              f"done 文本被情绪影响: {done1.get('text')!r} -> {done2.get('text')!r}")
        check(types2 == types1, f"事件序被情绪影响: {types1} -> {types2}")
        check(frames2 == frames1, "音频帧（头/载荷）被情绪影响")
        line2 = await _wait_log(emo, "src=asr")
        check("emotion=HAPPY" in line2, f"应记录 emotion=HAPPY: {line2.strip()!r}")
        check("event=Speech" in line2, f"应记录 event=Speech: {line2.strip()!r}")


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
