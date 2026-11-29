"""E2E user-partial-first：用户边说话，识别文本先以 final=false 上屏（草稿），
说完再以 final=true 定稿；同一次发言里草稿只推一次（客户端原地改字的前提）。

依赖 fake asr 的流式能力（`streaming: true`）——非流式 provider 不会产出 partial。
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.e2e.harness import (E2EFailure, Server, WsClient, check,
                                 first_index, utterance_pcm)

SCENARIO = "user-partial-first"


def _is_transcript(it, want_final: bool) -> bool:
    return (it[0] == "event" and isinstance(it[1], dict)
            and it[1].get("type") == "input.transcript"
            and it[1].get("final") is want_final)


async def run():
    with Server(asr_extra={"streaming": True}) as srv:
        cli = await WsClient.connect(srv.ws_url)
        try:
            await cli.hello()
            await cli.send_pcm(utterance_pcm(1.0, 0.8))

            partial = (await cli.wait(
                lambda it: _is_transcript(it, False), 15, "transcript final=false"))[1]
            final = (await cli.wait(
                lambda it: _is_transcript(it, True), 15, "transcript final=true"))[1]

            check(bool((partial.get("text") or "").strip()),
                  f"草稿文本为空: {partial}")
            check(final.get("text") == partial.get("text"),
                  f"定稿文本应与草稿一致: {partial.get('text')!r} -> {final.get('text')!r}")

            ev = cli.events
            i_partial = first_index(ev, "input.transcript")
            i_final = -1
            for i, it in enumerate(ev):
                if _is_transcript(it, True):
                    i_final = i
                    break
            check(i_partial >= 0 and i_partial < i_final,
                  f"事件序错：草稿应先于定稿（partial={i_partial}, final={i_final}）")

            # 同一次发言只推一次草稿：推多次的话客户端会来回抖、历史也难对齐
            partials = [it for it in ev if _is_transcript(it, False)]
            check(len(partials) == 1, f"草稿应只推一次，实际 {len(partials)} 次")

            # 定稿之后才允许进 thinking：定稿前就开始生成，等于拿草稿去问模型
            i_th = -1
            for i, it in enumerate(ev):
                if (it[0] == "event" and isinstance(it[1], dict)
                        and it[1].get("type") == "session.state"
                        and it[1].get("v") == "thinking"):
                    i_th = i
                    break
            check(i_th < 0 or i_final < i_th,
                  f"事件序错：thinking 不应早于定稿（final={i_final}, thinking={i_th}）")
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
