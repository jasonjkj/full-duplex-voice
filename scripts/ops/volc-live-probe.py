#!/usr/bin/env python3
"""真链路冒烟：WS 推一段 PCM 语音 → 打印全链路事件与耗时（asr/llm/tts 全环节）。

用法（服务已在 8320 运行）：
    python3 scripts/ops/volc-live-probe.py [音频.pcm] [--ws ws://127.0.0.1:8320/ws]
                                           [--save-dir /tmp]

依赖：websockets（仅本探针）。PCM 格式：16k/mono/s16le。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import struct
import time

import websockets

T0 = time.time()


def el() -> str:
    return f"+{time.time() - T0:6.2f}s"


async def read_loop(ws, save_dir: str | None):
    n = 0
    try:
        async for msg in ws:
            if isinstance(msg, bytes):
                (hlen,) = struct.unpack(">I", msg[:4])
                header = json.loads(msg[4:4 + hlen].decode("utf-8"))
                n += 1
                if save_dir:
                    open(f"{save_dir}/sample_{n}.mp3", "wb").write(msg[4 + hlen:])
                print(f"{el()} [audio#{n}] {json.dumps(header, ensure_ascii=False)} "
                      f"{len(msg[4 + hlen:])}B")
            else:
                obj = json.loads(msg)
                t = obj.get("type")
                if t in ("input.transcript", "response.text.done"):
                    print(f"{el()} [{t}] {obj.get('text', '')!r}")
                elif t == "response.text.delta":
                    print(obj.get("text", ""), end="", flush=True)
                elif t == "session.state":
                    print(f"\n{el()} [state] {obj.get('v')}")
                else:
                    print(f"{el()} [{t}] {json.dumps(obj, ensure_ascii=False)[:160]}")
    except Exception as e:
        print(f"{el()} [read-loop 结束] {type(e).__name__}: {e}")


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("pcm", nargs="?", default="/tmp/probe.pcm")
    ap.add_argument("--ws", default="ws://127.0.0.1:8320/ws")
    ap.add_argument("--save-dir", default="")
    ap.add_argument("--tail-silence-s", type=float, default=1.0)
    ap.add_argument("--wait-s", type=float, default=20.0)
    a = ap.parse_args()

    payload = open(a.pcm, "rb").read() + b"\x00" * int(16000 * 2 * a.tail_silence_s)
    async with websockets.connect(a.ws, max_size=8 * 1024 * 1024) as ws:
        await ws.send(json.dumps({"type": "session.hello", "client": "web", "protocol": 1,
                                  "accept_audio": ["mp3"]}))
        task = asyncio.create_task(read_loop(ws, a.save_dir))
        await asyncio.sleep(0.2)
        print(f"{el()} [send] 推音频 {len(payload) / 2 / 16000:.2f}s")
        for i in range(0, len(payload), 640 * 25):   # 25 帧/包 ≈ 500ms，模拟真实上行
            await ws.send(payload[i:i + 640 * 25])
            await asyncio.sleep(0.5)
        await asyncio.sleep(a.wait_s)
        task.cancel()
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
