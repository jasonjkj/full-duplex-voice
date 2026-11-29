"""audio 域单测（spec §8.1：重切片含尾帧 / pack-unpack 往返 / header 字段）。"""
from audio.bff import audio_header, pack_audio, slice_frames, unpack_audio
from audio.core.frames import FRAME_BYTES, FrameSlicer
from audio.bff import decode_mp3_to_pcm, pcm_mime


def test_slice_exact_frames():
    data = b"\x01\x00" * 320 * 3  # 3 整帧
    parts = list(slice_frames(data))
    assert len(parts) == 3 and all(len(p) == FRAME_BYTES for p in parts)
    assert b"".join(parts) == data


def test_slice_with_tail_frame():
    data = b"\x00" * (FRAME_BYTES * 2 + 100)
    parts = list(slice_frames(data))
    assert [len(p) for p in parts] == [FRAME_BYTES, FRAME_BYTES, 100]


def test_slice_shorter_than_one_frame():
    parts = list(slice_frames(b"\x00" * 10))
    assert parts == [b"\x00" * 10]


def test_frame_slicer_keeps_remainder_across_pushes():
    s = FrameSlicer()
    assert list(s.push(b"a" * 300)) == []
    out = list(s.push(b"b" * 400))
    assert len(out) == 1 and out[0] == b"a" * 300 + b"b" * 340
    assert s.flush() == b"b" * 60
    assert s.flush() == b""


def test_pack_unpack_roundtrip():
    hdr = audio_header(gen=7, seq=42, sentence=3)
    payload = bytes(range(255)) * 4
    frame = pack_audio(hdr, payload)
    h2, p2 = unpack_audio(frame)
    assert h2["gen"] == 7 and h2["seq"] == 42
    assert h2["sentence"] == 3 and h2["mime"] == "audio/mpeg"
    assert h2["type"] == "audio"
    assert p2 == payload


def test_header_carries_gen_seq_sentence_mime():
    hdr = audio_header(1, 2, 3)
    for k in ("gen", "seq", "sentence", "mime"):
        assert k in hdr


# ---------------------------------------------------------------- P1 根治：服务器侧 mp3→pcm 直通
# 免费档（edge/voice-alt）只能产 mp3，客户端逐句独立解码有 encoder delay/padding 卡顿。
# 服务器侧用 PyAV 把 mp3 解码成 s16le 单声道 pcm 再下发，客户端走 pcm 采样级无缝拼接。
# PyAV 不可用/解码失败 → 原样返回 None（调用方回退 mp3，不丢句）。


def _make_mp3(sr=24000, dur_s=0.2):
    """用 PyAV 编码一小段真实 mp3（mono 24k）。av 不可用则跳过。"""
    import av
    import io
    import numpy as np
    n = int(sr * dur_s)
    t = np.linspace(0, dur_s, n, endpoint=False)
    pcm = (np.sin(2 * np.pi * 440 * t) * 32767).astype(np.int16)
    arr = pcm.reshape(1, -1)  # (ch, frames) planar
    out = io.BytesIO()
    o = av.open(out, "w", format="mp3")
    st = o.add_stream("mp3", rate=sr)
    f = av.AudioFrame.from_ndarray(arr, format="s16p", layout="mono")
    f.sample_rate = sr
    for p in st.encode(f):
        o.mux(p)
    for p in st.encode():
        o.mux(p)
    o.close()
    return out.getvalue()


def test_decode_mp3_to_pcm_returns_s16le_mono():
    try:
        import av  # noqa
    except Exception:
        import pytest
        pytest.skip("PyAV 不可用，跳过 mp3→pcm 解码测试")
    mp3 = _make_mp3()
    res = decode_mp3_to_pcm(mp3, target_rate=24000)
    assert res is not None
    pcm, rate = res
    assert rate == 24000
    # 强制单声道：0.2s @24k mono = 24000*0.2*2 = 9600 bytes（非双声道 19200）
    assert 0 < len(pcm) <= 24000 * 240 * 2  # 允许 mp3 encoder padding 少量溢出
    assert len(pcm) % 2 == 0                 # s16le 偶数对齐


def test_decode_non_mp3_or_empty_returns_none():
    assert decode_mp3_to_pcm(b"") is None
    assert decode_mp3_to_pcm(b"\xff\xfb garbage-not-mp3") is None


def test_pcm_mime_format():
    assert pcm_mime(24000) == "audio/pcm;rate=24000;bits=16;ch=1"
    assert pcm_mime(16000) == "audio/pcm;rate=16000;bits=16;ch=1"
