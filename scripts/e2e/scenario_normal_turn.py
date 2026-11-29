"""E2E normal-turn（spec §8.2）：注入合成 PCM 整句 →
transcript→thinking→audio(gen/seq 有序)→done 全序到达。offline（llm/tts=fake）。"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.e2e.harness import (DEFAULT_REPLY, MP3_PREFIX, E2EFailure, Server,
                                 WsClient, audio_frames, check, first_index,
                                 utterance_pcm)

SCENARIO = "normal-turn"


async def run():
    with Server() as srv:
        cli = await WsClient.connect(srv.ws_url)
        try:
            await cli.hello()
            await cli.send_pcm(utterance_pcm(1.0, 0.8))
            transcript = await cli.wait_event("input.transcript", 15)
            check(transcript.get("text") == "测试识别",
                  f"transcript.text: {transcript}")
            check(transcript.get("final") is True, "transcript.final 非 true")
            done = await cli.wait_event("response.text.done", 15)

            ev = cli.events
            i_tr = first_index(ev, "input.transcript")
            i_th = -1
            i_sp = -1
            for i, it in enumerate(ev):
                if it[0] == "event" and it[1].get("type") == "session.state":
                    if it[1].get("v") == "thinking" and i_th < 0:
                        i_th = i
                    if it[1].get("v") == "speaking" and i_sp < 0:
                        i_sp = i
            frames = audio_frames(ev)
            i_done = first_index(ev, "response.text.done")
            check(0 <= i_tr < i_th, "事件序错：transcript 应先于 thinking")
            check(i_th < i_sp, "事件序错：thinking 应先于 speaking")
            check(frames, "未收到任何下行音频帧")
            first_audio_i = next(i for i, it in enumerate(ev) if it[0] == "audio")
            check(i_sp < first_audio_i < i_done, "事件序错：speaking→audio→done")

            gens = {h["gen"] for h, _ in frames}
            check(gens == {0}, f"音频 gen 应全为 0: {gens}")
            seqs = [h["seq"] for h, _ in frames]
            check(seqs == sorted(seqs) and len(set(seqs)) == len(seqs),
                  f"音频 seq 未严格递增: {seqs}")
            sentences = sorted(h["sentence"] for h, _ in frames)
            check(sentences == [0, 1], f"应两句按序下发: {sentences}")
            for h, payload in frames:
                check(h.get("mime") == "audio/mpeg", f"mime: {h}")
                check(payload.startswith(MP3_PREFIX), "payload 非 mp3 帧头")
            check(done.get("gen") == 0, f"done.gen: {done}")
            check(done.get("text") == DEFAULT_REPLY,
                  f"done.text 应拼回完整回复: {done.get('text')!r}")

            # P1-2 逐句字幕：每句首帧下发前给句序 + 原文，客户端据此高亮当前朗读句
            sent_evs = [it[1] for it in ev if it[0] == "event"
                        and isinstance(it[1], dict) and it[1].get("type") == "response.audio.sentence"]
            check([e.get("i") for e in sent_evs] == [0, 1],
                  f"sentence 事件应按句序 [0,1] 下发: {[e.get('i') for e in sent_evs]}")
            check("".join((e.get("text") or "") for e in sent_evs) == DEFAULT_REPLY,
                  f"sentence 文本拼接应等于整轮回复: {sent_evs}")
            check(first_index(ev, "response.audio.sentence") < i_done, "sentence 不应晚于 done")
            # 每句的字幕事件必须早于该句第一个音频帧（否则客户端点亮就落后于声音）
            for k in range(len(sent_evs)):
                i_sent = next(i for i, it in enumerate(ev)
                              if it[0] == "event" and isinstance(it[1], dict)
                              and it[1].get("type") == "response.audio.sentence" and it[1].get("i") == k)
                i_frame = next(i for i, it in enumerate(ev)
                               if it[0] == "audio" and it[1].get("sentence") == k)
                check(i_sent < i_frame, f"第 {k} 句字幕应先于该句音频（{i_sent} vs {i_frame}）")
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
