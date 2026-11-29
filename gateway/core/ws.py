"""WS 端点 /ws 生命周期（spec §五）：

鉴权（失败 → 关闭码 4401）→ 收 hello（校验 protocol=1，否则 error fatal + 关闭）
→ SessionManager.handle_ws 编排（二进制帧重切 20ms 喂 VAD；文本帧 JSON 控制
barge_in/flush/reset/ping/text）→ 断线 finally 里 session.close()（gen++ 取消在途）。
"""
from __future__ import annotations

import json

from aiohttp import WSMsgType, web

from .auth import check_auth, origin_allowed

CLOSE_UNAUTHORIZED = 4401  # 应用层鉴权失败关闭码（spec §8.1 gateway 行）


class _ReplayWS:
    """首帧 hello 已被预检消费：先回放该帧，再透传真实 ws。

    保持 SessionManager.handle_ws 为 gateway 唯一编排入口（协议校验前置到接入层，
    不改动 session 域既有代码）。
    """

    def __init__(self, ws: web.WebSocketResponse, first) -> None:
        self._ws = ws
        self._first = first

    def __getattr__(self, name):
        return getattr(self._ws, name)

    def __aiter__(self):
        return self._iterate()

    async def _iterate(self):
        yield self._first
        async for msg in self._ws:
            yield msg


async def ws_handler(request: web.Request) -> web.WebSocketResponse:
    gw = request.app["cfg"].get("gateway") or {}

    # P1-2：升级前先校验 Origin（浏览器 CSRF 面）。must 在 prepare 之前拒绝，
    # 否则等于先建立了 101 握手再关，白送一次连接建立。
    if not origin_allowed(request, request.app.get("allowed_origins")):
        return web.Response(status=403, text="origin not allowed")

    ws = web.WebSocketResponse(
        heartbeat=float(gw.get("heartbeat_s", 25)),
        max_msg_size=int(gw.get("max_msg_bytes", 4194304)),
    )
    await ws.prepare(request)

    if not check_auth(request):
        await ws.close(code=CLOSE_UNAUTHORIZED, message=b"unauthorized")
        return ws

    first = await ws.receive()
    if first.type in (WSMsgType.CLOSE, WSMsgType.CLOSING,
                      WSMsgType.CLOSED, WSMsgType.ERROR):
        return ws

    hello = None
    if first.type == WSMsgType.TEXT:
        try:
            hello = json.loads(first.data)
        except (ValueError, UnicodeDecodeError):
            hello = None
    expected = int(gw.get("protocol_version", 1))
    if not (isinstance(hello, dict) and hello.get("type") == "session.hello"
            and hello.get("protocol") == expected):
        await ws.send_str(json.dumps({
            "type": "error", "code": "protocol",
            "text": f"首帧必须是 hello 且 protocol={expected}",
            "fatal": True,
        }, ensure_ascii=False))
        await ws.close()
        return ws

    await request.app["session_manager"].handle_ws(_ReplayWS(ws, first))
    return ws
