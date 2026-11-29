"""二期-4「先暂停后裁决」：出声期听到人声先闭嘴，误判窗口内按 ASR 判真打断还是误判。

方案 D（2026-11-08 拍板，2026-11-08 结构对齐后窗口 500ms → 1500ms）：
  ① 出声期 VAD 起句 → 不取消生成，发 `response.audio.pause`，turn 留着；
  ② 裁决窗（`barge.false_interruption_ms`，缺省 1500ms）到 → 有实义转写则真打断
     （response.interrupt + 清缓冲），没有则 `response.audio.resume` 接着播；
  ③ 抖动保护：3s 内已 resume 两次 → 下一次人声直接打断，不再暂停。

判据全部复用 `session/core/barge.py::BargeJudge`，不接大模型。
"""
import asyncio

import pytest

pytestmark = pytest.mark.asyncio

from session.tests.test_session import (  # noqa: E402
    LOUD_FRAME, SILENT_FRAME, make_session,
)


def _session(text: str, *, streaming: bool = True, mode: str = "auto",
             window_ms: int = 50):
    sess = make_session(
        asr_text=text, barge_mode=mode,
        asr_extra={"providers": {"fake": {"text": text, "streaming": streaming}}})
    # 缩短误判窗口，测试不必真等 1500ms（生产值是 barge.false_interruption_ms）
    sess.false_interruption_ms = window_ms
    return sess


async def _wait_for(cond, timeout: float = 1.0) -> bool:
    """等条件成立（不靠固定 sleep 卡时钟，避免慢机器上 flaky）。"""
    loop = asyncio.get_running_loop()
    end = loop.time() + timeout
    while loop.time() < end:
        if cond():
            return True
        await asyncio.sleep(0.01)
    return cond()


async def test_pause_on_voice_without_cancel():
    """起句即暂停：先发 pause，gen 不变（生成从未取消），也不发 interrupt。"""
    sess = _session("嗯")
    await sess.services.asr.warmup()
    sess.speaking = True
    await sess.on_audio(LOUD_FRAME * 10)       # 200ms 有声 → VAD start

    assert "response.audio.pause" in sess.ws.types()
    assert sess.paused is True
    assert sess.gen == 0                       # 没有取消生成
    assert "response.interrupt" not in sess.ws.types()


async def test_resume_on_filler():
    """裁决窗内只有附和声（「嗯」）→ 误打断：发 resume，接着播，世代不变。"""
    sess = _session("嗯")
    await sess.services.asr.warmup()
    sess.speaking = True
    await sess.on_audio(LOUD_FRAME * 10)

    await _wait_for(lambda: "response.audio.resume" in sess.ws.types())

    assert "response.audio.resume" in sess.ws.types()
    assert sess.paused is False
    assert sess.gen == 0
    assert "response.interrupt" not in sess.ws.types()


async def test_interrupt_cancels_pause_window():
    """关键词在暂停后立即命中 → interrupt 撤掉裁决窗，不得事后再补一个 resume。"""
    sess = _session("打断")
    await sess.services.asr.warmup()
    sess.speaking = True
    await sess.on_audio(LOUD_FRAME * 10)

    assert "response.audio.pause" in sess.ws.types()
    assert "response.interrupt" in sess.ws.types()
    assert sess.paused is False

    await asyncio.sleep(0.15)                  # 等过一个完整裁决窗
    assert "response.audio.resume" not in sess.ws.types()


async def test_paused_playback_done_rejected_then_rearmed():
    """暂停中客户端不会真的排空：done 必须被拒；resume 后兜底 timer 重新 arm。"""
    sess = _session("嗯")
    await sess.services.asr.warmup()
    sess.speaking = True
    sess.playback_pending = True
    sess.final_gen = sess.gen
    await sess.on_audio(LOUD_FRAME * 10)

    await sess.finish_playback(sess.gen)
    assert sess.playback_pending is True       # 暂停中不得收尾

    await _wait_for(lambda: not sess.paused)
    assert "response.audio.resume" in sess.ws.types()
    assert sess._playback_timer is not None    # 恢复后按剩余音频重 arm


async def test_interrupt_on_real_content():
    """裁决窗内 ASR 有实义字 → 真打断（cancel + response.interrupt）。"""
    sess = _session("这个回答太长了")
    await sess.services.asr.warmup()
    sess.speaking = True
    await sess.on_audio(LOUD_FRAME * 10)

    await _wait_for(lambda: "response.interrupt" in sess.ws.types())

    assert "response.interrupt" in sess.ws.types()
    assert sess.paused is False
    assert sess.gen == 1
    types = sess.ws.types()
    assert types.index("response.audio.pause") < types.index("response.interrupt")


async def test_jitter_guard_stops_pausing():
    """3s 内已 resume 两次 → 第三次起句退回改造前行为：不暂停，也不「出声即打断」。"""
    sess = _session("嗯")
    await sess.services.asr.warmup()
    sess.speaking = True

    for _ in range(2):
        await sess.on_audio(LOUD_FRAME * 10)
        await _wait_for(lambda: not sess.paused)
        assert sess.paused is False
        await sess.on_audio(SILENT_FRAME * 45)     # 收句，VAD 归位

    pauses_before = sess.ws.types().count("response.audio.pause")
    await sess.on_audio(LOUD_FRAME * 10)           # 第三次起句
    assert sess.ws.types().count("response.audio.pause") == pauses_before
    assert sess.paused is False
    # 退化 = 交给原裁决（附和声不该成立），不是「一听声音就掐」
    assert "response.interrupt" not in sess.ws.types()
    assert sess.gen == 0


async def test_window_error_still_resumes(monkeypatch):
    """裁决窗自身抛异常 → 撤销暂停必须补发 resume（A3，2026-11-13）。

    修前只清服务端 `paused` 不发帧，客户端会永远冻在暂停态（本地无声、服务端还在出音频）。
    """
    sess = _session("嗯", window_ms=200)
    await sess.services.asr.warmup()
    sess.speaking = True
    await sess.on_audio(LOUD_FRAME * 10)
    assert "response.audio.pause" in sess.ws.types()

    def boom(*_a, **_kw):
        raise RuntimeError("boom")

    # 裁决入口已收口到统一闸（_barge_decide → turngate.classify）；这里让裁决本身抛错，
    # 验的是 `_pause_window` 的兜底补 resume，不是某一条子判定。
    monkeypatch.setattr(sess, "_barge_decide", boom)

    await _wait_for(lambda: "response.audio.resume" in sess.ws.types())
    assert "response.audio.resume" in sess.ws.types()
    assert sess.paused is False
    assert "response.interrupt" not in sess.ws.types()


async def test_no_stream_no_pause():
    """非流式 ASR：裁决窗内没有 partial，不暂停（行为与改造前一致）。"""
    sess = _session("嗯", streaming=False)
    await sess.services.asr.warmup()
    sess.speaking = True
    await sess.on_audio(LOUD_FRAME * 10)

    assert sess.stream is None
    assert "response.audio.pause" not in sess.ws.types()
    assert sess.paused is False
