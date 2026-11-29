"""E2E auth-fail-closed（spec §8.2）：token 已配置时，
无 token / 错 token / 正确 token 走 legacy `?token=` → 一律 WS 4401 关闭；
正确 token 换一次性 ticket 后放行（双面）。offline。"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import websockets
from websockets.exceptions import ConnectionClosed

from scripts.e2e.harness import E2EFailure, Server, WsClient, check

SCENARIO = "auth-fail-closed"
TOKEN = "e2e-secret-token"


async def close_code(uri: str) -> int | None:
    ws = await websockets.connect(uri)
    try:
        await ws.recv()
    except ConnectionClosed as e:
        return e.code
    finally:
        if ws.close_code is None:
            await ws.close()
    return ws.close_code


async def run():
    with Server(token=TOKEN) as srv:
        base = f"ws://127.0.0.1:{srv.port}/ws"
        code = await close_code(base)                          # 无 token
        check(code == 4401, f"无 token 应 4401，实得 {code}")
        code = await close_code(f"{base}?token=wrong-token")   # 错 token
        check(code == 4401, f"错 token 应 4401，实得 {code}")
        # legacy 入口：query token 已封禁，正确 token 也一样被拒
        code = await close_code(srv.ws_url_query_token)
        check(code == 4401, f"query token（含正确 token）应 4401，实得 {code}")
        # 现行口径：正确 token 换票后放行
        cli = await WsClient.connect(srv.ws_url)
        try:
            ready = await cli.hello()
            check(ready.get("protocol") == 1, f"换票后应正常握手: {ready}")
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
