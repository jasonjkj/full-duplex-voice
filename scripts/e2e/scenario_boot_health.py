"""E2E boot-health（spec §8.2）：启动（asr=fake）→ health → WS hello
→ ready 事件字段齐全，protocol=1。offline。"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from scripts.e2e.harness import E2EFailure, Server, WsClient, check

SCENARIO = "boot-health"


async def run():
    with Server() as srv:
        h = srv.health
        check(h.get("ok") is True, f"health.ok 非 true: {h}")
        check((h.get("asr") or {}).get("state") == "ready", f"health.asr: {h.get('asr')}")
        check((h.get("llm") or {}).get("provider") == "fake", f"health.llm: {h.get('llm')}")
        chain = (h.get("tts") or {}).get("chain")
        check(isinstance(chain, list) and chain, f"health.tts.chain: {h.get('tts')}")
        blob = str(h)
        check("key" not in blob.lower() or "api_key" not in blob.lower(),
              "health 疑似泄漏 key 字段")

        cli = await WsClient.connect(srv.ws_url)
        try:
            ready = await cli.hello()
        finally:
            await cli.close()
        check(ready.get("protocol") == 1, f"ready.protocol: {ready.get('protocol')}")
        check(ready.get("session_id"), "ready.session_id 缺失")
        check((ready.get("asr") or {}).get("state") == "ready", f"ready.asr: {ready.get('asr')}")
        check((ready.get("llm") or {}).get("provider") == "fake",
              f"ready.llm: {ready.get('llm')}")
        check(isinstance((ready.get("tts") or {}).get("chain"), list),
              f"ready.tts: {ready.get('tts')}")
        client = ready.get("client") or {}
        check(float(client.get("barge_in_rms", 0)) > 0, f"ready.client: {client}")
        check(int(client.get("frame_ms", 0)) == 20, f"ready.client.frame_ms: {client}")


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
