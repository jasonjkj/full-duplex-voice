"""audio 域统一入口：进程内 facade + CLI 壳（inspect / selftest）。"""
from __future__ import annotations

import sys
from pathlib import Path

from .core import codec, decode, frames


def slice_frames(data: bytes, frame_bytes: int = frames.FRAME_BYTES):
    return frames.slice_frames(data, frame_bytes)


def decode_mp3_to_pcm(mp3: bytes, target_rate: int = decode.DEFAULT_RATE):
    """mp3 → (s16le 单声道 pcm, 采样率)；失败/不可用 → None（调用方回退 mp3）。

    服务器侧 mp3→pcm 直通（免费档卡顿根治）：让 A 档（edge/voice-alt）的 mp3
    也吃到 B 档 pcm 的「采样级无缝拼接」红利。解码失败原样回退，不崩不丢句。
    """
    return decode.mp3_to_pcm16_mono(mp3, target_rate=target_rate)


def pcm_mime(rate: int) -> str:
    """拼 pcm 下行 mime（与 codec.MIME_PCM 同源约定）。"""
    return f"{codec.MIME_PCM};rate={rate};bits=16;ch=1"


def make_slicer(frame_bytes: int = frames.FRAME_BYTES) -> frames.FrameSlicer:
    return frames.FrameSlicer(frame_bytes)


def pack_audio(header: dict, payload: bytes) -> bytes:
    return codec.pack_audio(header, payload)


def unpack_audio(frame: bytes):
    return codec.unpack_audio(frame)


def audio_header(gen: int, seq: int, sentence: int, mime: str = codec.MIME_MP3,
                 last: bool | None = None) -> dict:
    return codec.audio_header(gen, seq, sentence, mime, last)


# ----------------------------------------------------------------- CLI
def _selftest() -> int:
    data = bytes(range(256)) * 5  # 1280B = 2 整帧（640B），无残尾
    parts = list(frames.slice_frames(data))
    assert [len(p) for p in parts] == [640, 640], parts
    parts2 = list(frames.slice_frames(data + b"x" * 17))
    assert [len(p) for p in parts2] == [640, 640, 17], [len(p) for p in parts2]
    slicer = frames.FrameSlicer()
    got = list(slicer.push(b"a" * 300)) + list(slicer.push(b"b" * 400))
    assert len(got) == 1 and got[0] == b"a" * 300 + b"b" * 340
    assert slicer.flush() == b"b" * 60
    hdr = codec.audio_header(gen=3, seq=17, sentence=2)
    packed = codec.pack_audio(hdr, b"MP3PAYLOAD")
    h2, p2 = codec.unpack_audio(packed)
    assert h2 == hdr and p2 == b"MP3PAYLOAD"
    print("[audio] selftest ok")
    return 0


def _inspect(path: Path) -> int:
    data = path.read_bytes()
    print(f"[audio] {path.name}: {len(data)}B")
    try:
        header, payload = codec.unpack_audio(data)
        print(f"[audio] 已封包帧: header={header} payload={len(payload)}B")
        return 0
    except ValueError:
        pass
    n_full, rem = divmod(len(data), frames.FRAME_BYTES)
    print(f"[audio] 裸 PCM 看待: {n_full} 个 20ms 整帧 + 残尾 {rem}B"
          f"（约 {len(data) / 2 / frames.SAMPLE_RATE:.2f}s @16k pcm16）")
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    cmd = args[0] if args else "selftest"
    if cmd == "selftest":
        return _selftest()
    if cmd == "inspect" and len(args) == 2:
        return _inspect(Path(args[1]))
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
