"""下行二进制音频帧封包（spec §5.2）：

[0:4)            u32 大端 header_len
[4:4+len)        JSON 头 utf8：{"type":"audio","gen":3,"seq":17,"sentence":2,"mime":"audio/mpeg"}
[4+len..)        音频 payload（整句 mp3）

v1.6 流式分片：一句可切成多帧下发，JSON 头多一个可选字段 `last`：
- `last: true`  = 本句最后一帧（整句路径每句只有一帧，恒 true）
- `last: false` = 还有后续分片
老客户端不认 `last` 也能按句播放（**A 档可用性的协议保底**）。

mime 由**产出这段音频的 provider** 声明（见 tts/providers/*.py 的 MIME），
经 engine → pipeline → session 透传到头里，本域只负责搬运、不负责猜。
"""
from __future__ import annotations

import json
import struct
from typing import Any

MIME_MP3 = "audio/mpeg"
#: PCM 裸采样（s16le）。参数跟在 mime 后面：`audio/pcm;rate=24000;bits=16;ch=1`。
#: 之所以把参数写进 mime 而不是新增头字段：格式参数属于「这段音频是什么」，
#: 跟 mime 天生一体，前端一次解析完，协议不用为 PCM 单开字段。
MIME_PCM = "audio/pcm"
#: 缺省格式（老 provider 未声明 MIME 时的兜底，等价于历史行为）
DEFAULT_MIME = MIME_MP3


def pack_audio(header: dict[str, Any], payload: bytes) -> bytes:
    h = dict(header)
    h.setdefault("type", "audio")
    raw = json.dumps(h, ensure_ascii=False).encode("utf-8")
    return struct.pack(">I", len(raw)) + raw + payload


def unpack_audio(frame: bytes) -> tuple[dict[str, Any], bytes]:
    if len(frame) < 4:
        raise ValueError("帧过短：不足 4B header_len")
    (hlen,) = struct.unpack(">I", frame[:4])
    if len(frame) < 4 + hlen:
        raise ValueError(f"帧截断：声明 header_len={hlen}，实到 {len(frame) - 4}B")
    header = json.loads(frame[4:4 + hlen].decode("utf-8"))
    return header, frame[4 + hlen:]


def audio_header(gen: int, seq: int, sentence: int, mime: str = MIME_MP3,
                 last: bool | None = None) -> dict[str, Any]:
    """last=None 表示「不分片」（老行为，老客户端视为整句）；分片时显式给 true/false。"""
    h: dict[str, Any] = {"type": "audio", "gen": gen, "seq": seq,
                         "sentence": sentence, "mime": mime}
    if last is not None:
        h["last"] = last
    return h
