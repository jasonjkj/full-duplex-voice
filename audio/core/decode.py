"""mp3 → 裸 PCM 解码（免费档卡顿根治的服务器侧落点）。

背景（docs/pitfalls.md 一字一卡 + 一卡一句）：A 档（edge-direct / voice-alt）
只能产出 mp3，客户端逐片 `decodeAudioData` / 每句 new 一个 MediaPlayer，
每次都是全新解码会话 —— 解码器状态清零、每片自带 encoder delay / padding 静音，
于是句与句之间既有静音缝、又有波形跳变的 click，听感正是「一卡一卡 + 一句一卡」。
B 档早已靠 provider 直接产出 pcm 根治（采样级首尾相接，零边界伪影）。

本模块让 A 档也吃到同样的好处：**服务器侧把 mp3 解码成 s16le 裸采样再下发**，
客户端现有 pcm 直通路径（`audio/pcm;rate=..`）零改动地接管，句间采样级无缝。

纪律（对齐「无能力不崩」框架承诺）：
- `av`（PyAV，faster-whisper 已带入）不可用 → 原样返回 mp3（老行为，不崩不炸）。
- 解码失败 / 不是 mp3 / 产出空 → 原样返回 mp3（宁可退到老路径，也不丢这一句）。
- 强制单声道、目标采样率：mp3 解码器常报 2ch（即使源是 mono），必须归一，
  否则客户端按 mime 里的 ch=1 解析却收到 2ch 采样 → 变调/杂音。
- 返回值带解码后采样率，调用方据此改写 mime。
"""
from __future__ import annotations

import io

#: 目标输出：s16le 单声道裸采样。edge-direct / voice-alt 都是 24kHz mono；
#: 解码时若源采样率不是它，`resample` 交给 PyAV 归一。
DEFAULT_RATE = 24000


def _av_importable() -> bool:
    try:
        import av  # noqa
        return True
    except Exception:
        return False


def mp3_to_pcm16_mono(mp3: bytes, *, target_rate: int = DEFAULT_RATE) -> tuple[bytes, int] | None:
    """mp3 bytes → (s16le 单声道 pcm, 采样率)。失败返回 None（调用方回退 mp3）。

    返回的采样率 = 实际 resample 后的 target_rate；调用方用它拼
    `audio/pcm;rate=<rate>;bits=16;ch=1`。
    """
    if not mp3:
        return None
    if not _av_importable():
        return None
    try:
        import av
    except Exception:
        return None

    try:
        container = av.open(io.BytesIO(mp3))
        stream = container.streams.audio[0]
        # 统一重采样到 s16p 单声道 + 目标采样率。**不能信任解码器原生格式**：
        # mp3 解出来通常是 fltp（float32，值域 ±1），按 s16p 假设直接 astype(int16)
        # 会把小数全部截断成 0 —— 服务器侧下发「全静音」的真实事故（2026-11-03 定位）。
        resample = av.audio.resampler.AudioResampler(
            format="s16p", layout="mono", rate=target_rate)
        chunks: list[bytes] = []
        for frame in container.decode(stream):
            if frame is None:
                continue
            for out in resample.resample(frame):
                chunks.append(_planar_to_s16le(out.to_ndarray()))
        # flush：重采样器内部缓冲的尾段采样要显式取出，否则句尾被截掉
        for out in resample.resample(None):
            chunks.append(_planar_to_s16le(out.to_ndarray()))
        container.close()
        if not chunks:
            return None
        data = b"".join(chunks)
        if not data:
            return None
        return data, target_rate
    except Exception:
        return None


def _planar_to_s16le(arr) -> bytes:
    """PyAV 的 `to_ndarray()` 返回 planar (channels, frames)。

    目标格式是 s16p（int16），但这里对 float 输入也做正确缩放（float32 值域 ±1
    → int16），避免任何一环格式退化时又输出全零静音。多声道取首声道
    （本场景源基本是 mono，mp3 解码器虚报 2ch，取首声道即可对齐客户端 ch=1）。
    """
    import numpy as np
    if arr.dtype.kind == "f":
        arr = (np.clip(arr, -1.0, 1.0) * 32767.0).astype(np.int16)
    else:
        arr = arr.astype(np.int16, copy=False)
    if arr.ndim == 1:
        return arr.tobytes()
    return arr[0].tobytes()
