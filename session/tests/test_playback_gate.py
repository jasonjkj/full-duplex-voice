"""播放状态机（PlaybackMixin.hold / resume / confirm_cut）：四态迁移与发帧纪律。

状态只决定「同一条下行帧发不发」，播放数据仍挂 Session；这里用最小桩驱动，
不碰 asyncio 定时器（`playback_pending=False`，resume 不会 arm cap）。
"""
from types import SimpleNamespace

import pytest

from session.core.playback import PlaybackMixin


class Stub(PlaybackMixin):
    def __init__(self):
        self.services = SimpleNamespace(playback_cap_s=3.0)
        self.gen = 3
        self.seq = 7
        self.speaking = False
        self.paused = False
        self._turn_audio_s = 0.0
        self.sent: list[dict] = []
        self._init_playback()

    async def send_json(self, obj):
        self.sent.append(obj)

    async def send_state(self, v, **kw):
        self.sent.append({"type": "session.state", "v": v})

    def frames(self, t):
        return [e for e in self.sent if e.get("type") == t]


@pytest.mark.asyncio
async def test_hold_sends_pause_once_and_is_idempotent():
    s = Stub()
    assert await s.hold("barge") is True
    assert await s.hold("barge") is True
    assert s._pb_state == s.PB_HOLD
    assert len(s.frames("response.audio.pause")) == 1


@pytest.mark.asyncio
async def test_resume_only_valid_from_hold():
    s = Stub()
    assert await s.resume("window") is False        # PLAYING 态：不发帧
    assert not s.frames("response.audio.resume")
    await s.hold("barge")
    assert await s.resume("window") is True
    assert await s.resume("window") is False        # 第二次 resume 无效
    assert len(s.frames("response.audio.resume")) == 1
    assert s._pb_state == s.PB_PLAYING


@pytest.mark.asyncio
async def test_confirm_cut_without_retain_goes_cut_and_blocks_resume():
    s = Stub()
    await s.confirm_cut("keyword:打断", retain_ms=0)
    cut = s.frames("response.interrupt")[-1]
    assert cut["retain_ms"] == 0
    assert cut["source"] == "keyword:打断"
    assert s._pb_state == s.PB_CUT
    assert await s.resume("auto") is False


@pytest.mark.asyncio
async def test_confirm_cut_with_retain_holds_and_can_resume():
    s = Stub()
    await s.confirm_cut("voice:900ms/3字", retain_ms=8000)
    cut = s.frames("response.interrupt")[-1]
    assert cut["retain_ms"] == 8000
    assert s._pb_state == s.PB_HOLD
    assert await s.resume("auto") is True
    assert s.frames("response.audio.resume")[-1]["gen"] == s.gen
