"""上行 PCM 重切片：任意长度二进制 → 定长帧（默认 20ms / 320 采样 / 640B）。"""
from __future__ import annotations

from typing import Iterator

import numpy as np

SAMPLE_RATE = 16000
CHANNELS = 1
FRAME_MS = 20
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1000   # 320
FRAME_BYTES = FRAME_SAMPLES * 2                  # 640（pcm16）


class FrameSlicer:
    """跨 buffer 保尾：残帧留存，下次拼上再切。"""

    def __init__(self, frame_bytes: int = FRAME_BYTES):
        self.frame_bytes = frame_bytes
        self._tail = b""

    def push(self, data: bytes) -> Iterator[bytes]:
        buf = self._tail + data
        pos = 0
        end = len(buf) - self.frame_bytes
        while pos <= end:
            yield buf[pos:pos + self.frame_bytes]
            pos += self.frame_bytes
        self._tail = buf[pos:]

    def flush(self) -> bytes:
        tail, self._tail = self._tail, b""
        return tail


def slice_frames(data: bytes, frame_bytes: int = FRAME_BYTES) -> Iterator[bytes]:
    """单次切片（含尾帧）：整帧依次吐出，最后不足一帧的残尾也作为尾帧吐出。"""
    pos = 0
    while pos + frame_bytes <= len(data):
        yield data[pos:pos + frame_bytes]
        pos += frame_bytes
    if pos < len(data):
        yield data[pos:]


def to_int16(frame: bytes) -> np.ndarray:
    return np.frombuffer(frame, dtype=np.int16)
