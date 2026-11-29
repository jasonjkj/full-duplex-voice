"""session 域统一入口：SessionManager facade（gateway 唯一调用点）+ CLI selftest。

Services 装配契约（由 gateway/core/wiring.py 注入）：
  vad_create() / asr / llm / tts / tts_stream / tts_lookahead / audio /
  sentence_cfg / barge_in_rms / frame_ms / protocol_version / idle_close_minutes / idle_remind_s
"""
from __future__ import annotations

import sys
import uuid

import aiohttp

from .core.session import Session, TYPED_MAX_CHARS

__all__ = ["SessionManager", "Session", "TYPED_MAX_CHARS"]


class SessionManager:
    def __init__(self, services):
        self.services = services

    async def handle_ws(self, ws) -> None:
        session = Session(ws, self.services, session_id=uuid.uuid4().hex[:8])
        try:
            async for msg in ws:
                if msg.type == aiohttp.WSMsgType.BINARY:
                    await session.on_audio(msg.data)
                elif msg.type == aiohttp.WSMsgType.TEXT:
                    import json
                    try:
                        m = json.loads(msg.data)
                    except Exception:
                        continue
                    await session.on_ctl(m)
        finally:
            await session.close()


# ----------------------------------------------------------------- CLI
def _selftest() -> int:
    """用 fake provider 空转一轮（无网络、无 whisper）。"""
    import asyncio
    import importlib

    async def run():
        llm = importlib.import_module("llm.bff").create(
            {"provider": "fake", "history_turns": 20,
             "persona": {"inject": "client", "system_prompt": "p"},
             "providers": {"fake": {"reply": "你好，主人。"}}})
        tts = importlib.import_module("tts.bff").create(
            {"provider": "fake", "providers": {"fake": {"type": "fake"}}})
        asr = importlib.import_module("asr.bff").create(
            {"provider": "fake", "providers": {"fake": {"text": "在呢"}}})
        await asr.warmup()
        vad_bff = importlib.import_module("vad.bff")
        audio_bff = importlib.import_module("audio.bff")
        tts_bff = importlib.import_module("tts.bff")
        import functools
        svc = type("Svc", (), {
            "vad_create": staticmethod(functools.partial(vad_bff.create)),
            "asr": asr, "llm": llm, "tts": tts,
            "tts_stream": staticmethod(tts_bff.stream_synth), "tts_lookahead": 1,
            "audio": audio_bff, "sentence_cfg": None,
            "barge_in_rms": 0.007, "frame_ms": 20, "protocol_version": 1})()

        class FakeWS:
            closed = False

            def __init__(self):
                self.sent = []

            async def send_str(self, s):
                self.sent.append(("json", s))

            async def send_bytes(self, b):
                self.sent.append(("bin", b))

        ws = FakeWS()
        sess = Session(ws, svc)
        await sess.on_ctl({"type": "session.hello", "client": "web", "protocol": 1})
        await sess.start_turn(b"\x01\x00" * 16000)
        assert sess.turn is not None
        await sess.turn
        kinds = [k for k, _ in ws.sent]
        assert "bin" in kinds, kinds  # 有音频帧下行
        print(f"[session] selftest ok（{kinds.count('json')} json / {kinds.count('bin')} bin）")

    asyncio.run(run())
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] == "selftest":
        return _selftest()
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
