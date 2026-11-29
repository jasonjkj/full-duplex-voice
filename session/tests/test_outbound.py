"""出站发送的现状行为钉死（S1 搬家前先在旧代码上跑绿）。

这批用例测的是**搬走之前代码实际怎么干**，不是「应该怎么干」：
凡现状看起来像 bug 的（如 `send_audio` 不推进 seq、媒体中途失败不回滚 seq），
一律照现状写断言并在用例 docstring 里标注，搬家阶段**不许顺手改**。
"""
import asyncio
import inspect
import json

import pytest

import audio.bff
from session.bff import Session
from session.core.media_tags import MEDIA_CHUNK


class RecWS:
    """记录型 WS：一份时间线上同时记文本帧与二进制帧，用来验证交错顺序。"""

    closed = False

    def __init__(self, fail_at: int | None = None,
                 exc: BaseException | None = None, slow: bool = False):
        self.log: list[tuple] = []
        self.fail_at = fail_at          # 第 N 次 send_bytes 抛错（0 起）
        self.exc = exc or ConnectionResetError()
        self.slow = slow                # True：send_bytes 里让出一次（配合并发用例）
        self._bytes_n = 0

    async def send_str(self, s):
        if self.fail_at is not None and self._bytes_n == self.fail_at:
            raise self.exc
        self.log.append(("json", json.loads(s)))

    async def send_bytes(self, b):
        if self.fail_at is not None and self._bytes_n == self.fail_at:
            raise self.exc
        self._bytes_n += 1
        if self.slow:
            await asyncio.sleep(0)
        self.log.append(("bytes", *audio.bff.unpack_audio(b)))

    # ---- 断言辅助
    def events(self):
        return [e[1] for e in self.log if e[0] == "json"]

    def frames(self):
        return [(e[1], e[2]) for e in self.log if e[0] == "bytes"]

    def types(self):
        return [e["type"] for e in self.events()]


def make_session(ws=None) -> Session:
    svc = type("Svc", (), {
        "vad_create": staticmethod(lambda: object()),
        "sentence_cfg": None,
        "audio": audio.bff,
        "asr": None, "tts": None,             # 用例不跑 ASR/TTS，只为过 __init__ 赋值
    })()
    return Session(ws or RecWS(), svc)


# ------------------------------------------------------------------ send_json
async def test_send_json_preserves_call_order_and_utf8():
    sess = make_session()
    await sess.send_json({"type": "a", "text": "你好"})
    await sess.send_json({"type": "b", "text": "再见"})
    assert sess.ws.types() == ["a", "b"]
    assert sess.ws.events()[0]["text"] == "你好"


async def test_send_json_preserves_key_order():
    """ensure_ascii=False + dict 原序：客户端解析依赖 type 在最前（现状）。"""
    sess = make_session()
    await sess.send_json({"type": "session.state", "v": "idle"})
    assert list(sess.ws.events()[0].keys()) == ["type", "v"]


async def test_send_json_silent_when_ws_closed():
    sess = make_session()
    sess.ws.closed = True
    await sess.send_json({"type": "x"})          # 现状：静默返回，不抛
    assert sess.ws.log == []


async def test_send_json_swallows_connection_reset():
    sess = make_session(RecWS(fail_at=0, exc=ConnectionResetError()))
    await sess.send_json({"type": "x"})          # 现状：吞掉，不冒到会话层
    assert sess.ws.log == []


async def test_send_json_swallows_runtime_error():
    sess = make_session(RecWS(fail_at=0, exc=RuntimeError("ws closed")))
    await sess.send_json({"type": "x"})
    assert sess.ws.log == []


async def test_send_json_large_and_empty_payload_not_chunked():
    """现状：文本帧一次发出，不按长度切分；空 dict 照发。"""
    sess = make_session()
    big = "长" * 200_000
    await sess.send_json({"type": "input.transcript", "text": big})
    await sess.send_json({})
    assert len(sess.ws.events()) == 2
    assert sess.ws.events()[0]["text"] == big
    assert sess.ws.events()[1] == {}


# ----------------------------------------------------------------- send_audio
async def test_send_audio_uses_current_seq_without_increment():
    """现状（疑似 bug，未改）：send_audio 不推进 seq，两段音频共用同一 seq。"""
    sess = make_session()
    await sess.send_audio(0, 0, b"\x01\x02")
    await sess.send_audio(0, 1, b"\x03\x04")
    assert sess.seq == 0
    assert [h["seq"] for h, _ in sess.ws.frames()] == [0, 0]


async def test_send_audio_header_shape_and_default_mime():
    sess = make_session()
    await sess.send_audio(0, 0, b"DATA")
    h, payload = sess.ws.frames()[0]
    assert payload == b"DATA"
    assert h == {"type": "audio", "gen": 0, "seq": 0, "sentence": 0,
                 "mime": "audio/mpeg"}                  # last=None → 无 last 键
    await sess.send_audio(0, 1, b"DATA", last=False, mime="audio/pcm;rate=24000")
    h2, _ = sess.ws.frames()[1]
    assert h2["last"] is False and h2["mime"] == "audio/pcm;rate=24000"


async def test_send_audio_empty_payload_still_emits_one_frame():
    sess = make_session()
    await sess.send_audio(0, 0, b"")
    assert len(sess.ws.frames()) == 1
    assert sess.ws.frames()[0][1] == b""


async def test_send_audio_silent_when_ws_closed():
    sess = make_session()
    sess.ws.closed = True
    await sess.send_audio(0, 0, b"DATA")
    assert sess.ws.log == []
    assert sess.seq == 0


async def test_send_audio_send_failure_is_silent():
    sess = make_session(RecWS(fail_at=0, exc=RuntimeError("boom")))
    await sess.send_audio(0, 0, b"DATA")
    assert sess.ws.log == []


async def test_send_audio_large_payload_is_single_frame():
    """现状：音频不做二次切分（分片是 client 侧/PCM 直通的事）。"""
    sess = make_session()
    data = b"\x00" * (4 * 1024 * 1024)
    await sess.send_audio(0, 0, data)
    assert len(sess.ws.frames()) == 1
    assert sess.ws.frames()[0][1] == data


# ----------------------------------------------------------------- send_media
async def test_send_media_small_file_single_part():
    sess = make_session()
    ok = await sess.send_media(0, {"data": b"IMG", "kind": "image",
                                   "mime": "image/png", "name": "a.png"},
                               sess.take_seq())
    assert ok is True                          # 全部分片发出 → 成功
    assert sess.seq == 1
    h, payload = sess.ws.frames()[0]
    assert payload == b"IMG"
    assert h == {"type": "image", "gen": 0, "seq": 1, "mime": "image/png",
                 "name": "a.png", "part": 0, "last": True}


async def test_send_media_multipart_part_order_and_total():
    sess = make_session()
    data = bytes(range(256)) * ((MEDIA_CHUNK * 2) // 256 + 7)   # 略超 2 块
    expected = -(-len(data) // MEDIA_CHUNK)
    await sess.send_media(0, {"data": data, "kind": "video"}, sess.take_seq())
    frames = sess.ws.frames()
    assert len(frames) == expected
    assert [h["part"] for h, _ in frames] == list(range(expected))
    assert [h["last"] for h, _ in frames] == [False] * (expected - 1) + [True]
    assert {h["seq"] for h, _ in frames} == {1}
    assert b"".join(p for _, p in frames) == data
    # 缺省 kind 补 image，缺省 mime/name 补通用值
    assert frames[0][0]["type"] == "video"


async def test_send_media_defaults_when_fields_absent():
    sess = make_session()
    await sess.send_media(0, {"data": b"X"}, sess.take_seq())
    h, _ = sess.ws.frames()[0]
    assert h["type"] == "image"
    assert h["mime"] == "application/octet-stream"
    assert h["name"] == "image"


async def test_send_media_empty_payload_sends_nothing():
    """空 data / 已关连接 → 不发帧、不碰 seq（取号在调用方）。"""
    sess = make_session()
    assert await sess.send_media(0, {"data": b""}, 1) is False
    assert await sess.send_media(0, {"data": None}, 1) is False
    assert sess.ws.log == []
    assert sess.seq == 0                       # 取号在调用方，send_media 不碰 seq


async def test_send_media_silent_when_ws_closed():
    sess = make_session()
    sess.ws.closed = True
    assert await sess.send_media(0, {"data": b"X" * (MEDIA_CHUNK * 2)}, 1) is False
    assert sess.ws.log == []
    assert sess.seq == 0                      # 关闭判定先于自增


async def test_send_media_aborts_remaining_parts_on_error():
    """中途失败 → 返回 False（供上层补旁白），后续块不发，seq 已 +1（按约定不回收）。"""
    sess = make_session(RecWS(fail_at=1, exc=RuntimeError("boom")))
    data = b"x" * (MEDIA_CHUNK * 3)
    ok = await sess.send_media(0, {"data": data}, sess.take_seq())
    assert ok is False                         # 失败必须可被调用方看见
    assert len(sess.ws.frames()) == 1          # 只成功发出第 0 块
    assert sess.seq == 1                       # 失败不回滚 seq


async def test_media_takes_exactly_one_seq_and_send_media_only_uses_it():
    """一次媒体只取一号：取号由调用方显式完成，`send_media` 不再自己 +1。

    口径（2026-11-05）：失败/取消时 `media_abort` 必须用**真实取到的号**，
    不靠 `before + 1` 外部推导；因此取号要发生在进入任何 await 之前、且只取一次。
    改前：`send_media` 内部 `self.seq += 1`，调用方无法在取消窗口里拿到号（红）。
    """
    sess = make_session()
    seq = sess.take_seq()
    await sess.send_media(0, {"data": b"IMG"}, seq)
    assert sess.seq == 1                       # 只取了一号（send_media 不再自增）
    assert sess.ws.frames()[0][0]["seq"] == seq == 1

    await sess.send_media(0, {"data": b"IMG"}, sess.take_seq())
    assert sess.seq == 2


# --------------------------------------------------------- 顺序 / seq / 并发
async def test_text_audio_text_interleave_keeps_order():
    sess = make_session()
    await sess.send_json({"type": "input.transcript", "text": "在呢", "final": True})
    await sess.send_audio(0, 0, b"AUDIO")
    await sess.send_json({"type": "response.text.delta", "text": "你好"})
    assert [e[0] for e in sess.ws.log] == ["json", "bytes", "json"]
    assert sess.ws.log[1][1]["seq"] == 0       # 音频取当时 seq（0）
    assert [e[1]["type"] for e in sess.ws.log if e[0] == "json"] == \
        ["input.transcript", "response.text.delta"]


async def test_seq_never_resets_across_turns(monkeypatch):
    """现状：start_turn 不重置 seq；interrupt 会 +1（seq 只增不减）。"""
    from session.core import session as core

    class HangTurn:
        def __init__(self, s):
            self.s = s

        async def run(self, pcm, gen, text=None, meta=None):
            await asyncio.sleep(3600)

    monkeypatch.setattr(core, "TurnRunner", HangTurn)
    sess = make_session()
    await sess.send_media(0, {"data": b"X"}, sess.take_seq())
    await sess.send_media(0, {"data": b"X"}, sess.take_seq())
    before = sess.seq
    await sess.start_turn(b"")                 # 起新一轮不碰 seq
    assert sess.seq == before
    sess.turn.cancel()
    with pytest.raises(asyncio.CancelledError):
        await sess.turn
    sess.speaking = True
    await sess.interrupt(source="client")
    assert sess.seq == before + 1
    intr = [e for e in sess.ws.events() if e["type"] == "response.interrupt"][0]   # 其后还有 state 帧
    assert intr["seq"] == before + 1


async def test_seq_unique_under_concurrent_sends():
    sess = make_session(RecWS(slow=True))
    await asyncio.gather(*[
        sess.send_media(0, {"data": b"X" * (MEDIA_CHUNK * 2)}, sess.take_seq())
        for _ in range(5)
    ])
    seqs = [h["seq"] for h, _ in sess.ws.frames()]
    assert sess.seq == 5
    assert sorted(set(seqs)) == [1, 2, 3, 4, 5]     # 无重号


async def test_send_audio_seq_snapshot_survives_concurrent_media():
    """P2-2：send_audio 入口同步取 seq，转码 await 期间媒体不得抢走同一个号。"""
    sess = make_session(RecWS(slow=True))

    async def slow_transcode(mime, data):
        await asyncio.sleep(0)                  # 让出：媒体有机会插进来自增 seq
        return mime, data

    sess.services.pcm_transcode = slow_transcode

    async def send_media():
        # 取号放在协程内：音频已先同步取走 0，媒体随后取到 1（真实交错时序）
        await sess.send_media(0, {"data": b"IMG"}, sess.take_seq())

    await asyncio.gather(
        sess.send_audio(0, 0, b"AUDIO", mime="audio/mpeg"),
        send_media(),
    )
    seqs = sorted(h["seq"] for h, _ in sess.ws.frames())
    assert seqs == [0, 1]                       # 改前：音频转码后才取号 → [1, 1] 重号


async def test_cancel_propagates_from_send():
    """现状：CancelledError 是 BaseException，不被 except 吞，直接上抛。"""
    class HangWS(RecWS):
        async def send_bytes(self, b):
            await asyncio.sleep(3600)

    sess = make_session(HangWS())
    task = asyncio.create_task(sess.send_audio(0, 0, b"DATA"))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task


# ------------------------------------------------------------- 搬家契约（S1）
def test_outbound_symbols_importable_and_signatures_match():
    """三个发送函数可从 outbound 导入，参数名/默认值与原型逐项一致。"""
    from session.core.outbound import OutboundMixin

    want = {
        "send_json": (["self", "obj"], {}),
        "send_audio": (["self", "gen", "sentence", "data", "last", "mime"],
                       {"last": None, "mime": None}),
        "send_media": (["self", "gen", "info", "seq"], {}),
    }
    for name, (params, defaults) in want.items():
        fn = getattr(OutboundMixin, name)
        sig = inspect.signature(fn)
        assert list(sig.parameters) == params
        assert {k: v.default for k, v in sig.parameters.items()
                if v.default is not inspect._empty} == defaults
        assert inspect.iscoroutinefunction(fn)


def test_session_inherits_outbound_without_override():
    """Session 直接用 outbound 的函数对象（无薄包装/无二次分叉）。"""
    from session.core.outbound import OutboundMixin

    for name in ("send_json", "send_audio", "send_media"):
        assert getattr(Session, name) is getattr(OutboundMixin, name)


def test_turn_imports_session_unchanged():
    """`turn.py` 一行不改 → 仍可从原路径导入。"""
    from session.core.turn import TurnRunner

    assert callable(TurnRunner)


async def test_seq_is_instance_level():
    a, b = make_session(), make_session()
    await a.send_media(0, {"data": b"X"}, a.take_seq())
    assert a.seq == 1 and b.seq == 0
