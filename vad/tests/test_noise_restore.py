"""二期-2「播完还原」：外放回声把噪声基线顶高，AI 一停就拉回播放前快照。

聋窗来源见 `docs/plans/2026-11-08-语音体验-问题核查台账.md:37-48`：
回声残留被当成「环境噪声」学进去 → 门槛跟着高 → AI 停下后半天听不见人声。
"""
import numpy as np
import pytest

from vad.bff import create

FRAME = 320  # 20ms @16k


def frame_at(rms: float):
    """构造一帧目标 RMS 的方波（RMS 可精确算，便于断言 EMA 变化量）。"""
    amp = rms * 32767.0
    return np.where(np.arange(FRAME) % 2 == 0, amp, -amp).astype(np.int16)


@pytest.fixture()
def vad():
    return create({"provider": "energy", "providers": {"energy": {}}})


def test_restore_pulls_back_to_snapshot(vad):
    before = vad.noise
    vad.set_playback(True)
    vad.noise = before * 3.0          # 播放期回声污染基线
    vad.set_playback(False)
    assert vad.noise == pytest.approx(before)


def test_restore_emits_trace(vad):
    events = []
    vad.set_trace(lambda kind, **f: events.append((kind, f)))
    vad.set_playback(True)
    vad.noise = 0.03
    vad.set_playback(False)
    kinds = [k for k, _ in events]
    assert "noise_restore" in kinds
    _, fields = next((k, f) for k, f in events if k == "noise_restore")
    assert fields["before"] == pytest.approx(0.03)
    assert fields["after"] == pytest.approx(0.006)


def test_no_restore_without_playback(vad):
    vad.noise = 0.02
    vad.set_playback(False)          # 没进过播放：不该动基线
    assert vad.noise == pytest.approx(0.02)


def test_repeated_playback_true_keeps_first_snapshot(vad):
    vad.set_playback(True)
    vad.noise = 0.02
    vad.set_playback(True)           # 重复置位不许覆盖快照
    vad.noise = 0.03
    vad.set_playback(False)
    assert vad.noise == pytest.approx(0.006)


def test_fast_up_after_restore(vad):
    """还原后允许快速向上自适应：环境真变吵时不能一直低估。"""
    vad.set_playback(True)
    vad.set_playback(False)
    vad.push(frame_at(0.010))        # 低于门槛（0.018）→ 进入噪声学习
    assert vad.noise > 0.0063        # 普通 EMA 只到 0.00608


def test_near_threshold_quiet_speech_not_absorbed():
    """贴着门槛的小声人声不许被学成噪声。

    旧实现里 rms 只要低于门槛就整帧喂给噪声 EMA：小声说话（rms 0.0034~0.0069）会被
    当成环境噪声，门槛反过来被自己的声音顶高，形成「越小声越听不见」的正反馈
    （2026-11-09 实测：AI 刚播完 1s 内 noise 0.002→0.0106、thr 0.007→0.0323）。
    """
    vad = create({"provider": "energy", "providers": {"energy": {"thr_idle": 0.0035}}})
    for _ in range(200):                  # 安静 4s：基线压到地板
        vad.push(frame_at(0.0))
    floor = vad.noise
    for _ in range(50):                   # 1s 轻声：rms 0.0031，略低于门槛 0.0035
        vad.push(frame_at(0.0031))
    assert vad.noise == pytest.approx(floor)   # 基线不许被它顶起来


def test_fast_up_window_expires(vad):
    """快速自适应只是一段窗口，过期后回到原 EMA 速度。"""
    vad.set_playback(True)
    vad.set_playback(False)
    for _ in range(vad.fast_up_frames):
        vad.push(frame_at(0.010))
    settled = vad.noise
    vad.push(frame_at(0.010))
    # rel 放 1e-4：int16 量化让实际 RMS 与 0.010 差 ~1e-5，但「快速 4x」与「普通 1x」
    # 两条路的落点相差 ~1.5%，仍可判别。
    assert vad.noise == pytest.approx(
        settled * vad.ema["down"] + 0.010 * vad.ema["up"], rel=1e-4)
