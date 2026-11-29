"""端到端一轮延迟实测（模拟网页端：同一套 WS 协议，用 text 消息跳过 ASR）。

量的就是「用户说完 → AI 开口」拆成的几段：
  转写   发消息 → transcript
  思考   transcript → 第一个 delta（LLM 首字，慢的大头在这儿）
  合成   第一个 delta → 第一帧音频到达
  开口   发消息 → 第一帧音频到达（用户真正等的时间）

用法：
  python3 scripts/diag/ws_turn_latency.py --port 8320 --rounds 3
  python3 scripts/diag/ws_turn_latency.py --port 8321 --rounds 3
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import statistics
import time

import aiohttp

# 令牌只从环境读（不再硬编码进仓）；缺失时可用 --token 显式传入
TOKEN = os.environ.get("DOUBAO_VOICE_TOKEN", "")
TEXT = "用一句话说说今天适合做什么"


async def one_round(port: int, token: str, text: str):
    url = f"ws://127.0.0.1:{port}/ws"
    marks: dict[str, float] = {}
    async with aiohttp.ClientSession() as s:
        async with s.ws_connect(url, headers={"Authorization": f"Bearer {token}"}) as ws:
            t0 = time.monotonic()
            await ws.send_str(json.dumps(
                {"type": "session.hello", "client": "diag", "protocol": 1,
                 "accept_audio": ["pcm", "mp3"]}))
            async for msg in ws:
                now = time.monotonic() - t0
                if msg.type == aiohttp.WSMsgType.TEXT:
                    o = json.loads(msg.data)
                    typ = o.get("type")
                    if typ == "session.ready":
                        marks["ready"] = now
                        await ws.send_str(json.dumps({"type": "input.text", "content": text}))
                        marks["send"] = time.monotonic() - t0
                    elif typ == "input.transcript":
                        marks.setdefault("transcript", now)
                    elif typ == "response.text.delta":
                        marks.setdefault("first_delta", now)
                    elif typ == "response.text.done":
                        marks["done"] = now
                        break
                    elif typ == "error":
                        print("   服务端错误：", o)
                        return None
                elif msg.type == aiohttp.WSMsgType.BINARY:
                    marks.setdefault("first_audio", now)
                elif msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED,
                                  aiohttp.WSMsgType.ERROR):
                    break
    return {
        "转写": marks.get("transcript", 0) - marks.get("send", 0),
        "思考": marks.get("first_delta", 0) - marks.get("transcript", 0),
        "合成": marks.get("first_audio", 0) - marks.get("first_delta", 0),
        "开口": marks.get("first_audio", 0) - marks.get("send", 0),
        "整轮": marks.get("done", 0) - marks.get("send", 0),
    }


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8320)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--token", default=TOKEN)
    a = ap.parse_args()

    runs = []
    for i in range(a.rounds):
        r = await one_round(a.port, a.token, TEXT)
        if r is None:
            return 1
        runs.append(r)
        print(f"  第{i + 1}轮: " + " ".join(f"{k} {v:.2f}s" for k, v in r.items()))
        await asyncio.sleep(0.3)
    print(f"  → 中位数: " + " ".join(
        f"{k} {statistics.median([r[k] for r in runs]):.2f}s" for k in runs[0]))
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
