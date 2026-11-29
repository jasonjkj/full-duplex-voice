"""fake tts provider（e2e/单测专用）：返回确定性伪 mp3 payload。

配置：
- `fail: true`   每次合成抛错（测全链失败 → None）
- `slow_s: N`    每次合成睡 N 秒（测超时降级）
- `streaming: true` 声明具备流式能力，并把整句结果切成多片产出
                 （测「引擎有流式能力时确实走流式路径且 last 标记正确」，
                  不需要真连云端，也不花额度）
- `emotion_mode: param|inline|none`  扮演某种语气能力的 provider（探针用）
- `emotion_values: [...]` / `emotion_params: [...]`  能力白名单
- `emotion_fail: true`  收到非空 emotion 就抛错（测「能力声明撒谎」时的降级纪律）
- `stream_fail: true`   流式路径抛错、整句路径正常（测「流式失败回落整句」）
- `speaker_capable: true` 扮演「支持按连接换音色」的环（探针用）
- `section_capable: true` 扮演「支持跨句段落 id」的环（探针用）
"""
from __future__ import annotations

import hashlib
from typing import AsyncIterator

# 合法 mp3 帧头（0xFF 0xFB 起），便于下游/客户端按 mp3 看待
_PREFIX = b"\xff\xfb\x90\x00FAKE-MP3:"


class FakeTtsProvider:
    type = "fake"

    #: 能力声明（框架读取）。**None = 「我的能力看配置」**，框架会转问
    #: streaming_capable()；这样同一个 fake 能同时扮演「有流式」和「无流式」两种 provider。
    STREAMING = None

    #: 语气能力声明：**None = 「我的能力看配置」** → 框架转问 emotion_capable()。
    #: 与 STREAMING=None 同款：同一个 fake 能扮演 param / inline / none 三种 provider，
    #: 用来测「换 lane 不坏」而不必真接云端。
    EMOTION = None

    #: 音色能力声明：**None = 「我的能力看配置」** → 框架转问 speaker_capable()。
    #: 同一个 fake 能扮演「会换音色」（speaker_capable: true）和「不会换」两种环，
    #: 用来测「音色覆盖只投给有能力的环」。
    SPEAKER = None

    #: 段落能力声明：**None = 「我的能力看配置」** → 框架转问 section_capable()。
    #: 同一个 fake 能扮演「吃段落 id」和「不吃」两种环，用来测段落 id 只投给有能力的环。
    SECTION = None

    #: 产出格式声明（框架读取）：伪 payload 带合法 mp3 帧头，按 mp3 看待。
    MIME = "audio/mpeg"

    def __init__(self, cfg: dict):
        cfg = cfg or {}
        self.fail = bool(cfg.get("fail", False))
        self.slow_s = float(cfg.get("slow_s", 0) or 0)  # 模拟慢调用（超时降级测试用）
        self.calls = 0
        self._streaming = bool(cfg.get("streaming", False))
        self._pieces = max(1, int(cfg.get("stream_pieces", 3)))
        self._emotion_mode = cfg.get("emotion_mode")
        self._emotion_values = cfg.get("emotion_values")
        self._emotion_params = cfg.get("emotion_params")
        self._emotion_fail = bool(cfg.get("emotion_fail", False))
        self._stream_fail = bool(cfg.get("stream_fail", False))
        self._speaker_capable = bool(cfg.get("speaker_capable", False))
        self._section_capable = bool(cfg.get("section_capable", False))
        self.emotions: list = []              # 记录每次收到的 emotion（断言用）
        self.speakers: list = []              # 记录每次收到的 speaker（断言用）
        self.sections: list = []              # 记录每次收到的 section（断言用）
        self.texts: list[str] = []            # 记录每次收到的文本（断言标签剥没剥）

    def speaker_capable(self) -> bool:
        """扮演「支持按连接换音色」的环；帧内不读别的配置。"""
        return self._speaker_capable

    def section_capable(self) -> bool:
        """扮演「支持跨句段落 id」的环。"""
        return self._section_capable

    def emotion_capable(self):
        """扮演指定语气能力；返回值写法与 provider 的 EMOTION 声明一致。"""
        if not self._emotion_mode:
            return None
        if self._emotion_values or self._emotion_params:
            return {"mode": self._emotion_mode, "values": self._emotion_values,
                    "params": self._emotion_params}
        return self._emotion_mode

    # ---- 能力：依赖配置，用方法声明（框架 detect_capability 会优先读它）
    def streaming_capable(self) -> bool:
        return self._streaming

    def _whole(self, text: str) -> bytes:
        self.calls += 1
        if self.slow_s:
            import time
            time.sleep(self.slow_s)
        if self.fail:
            raise RuntimeError("fake tts 配置为失败")
        digest = hashlib.md5(text.encode("utf-8")).digest()[:16]
        return _PREFIX + digest

    def synthesize_sync(self, text: str, tmpdir=None, emotion=None,
                        speaker=None, section=None) -> bytes:
        self.texts.append(text)
        self.emotions.append(emotion)
        self.speakers.append(speaker)
        self.sections.append(section)
        if self._emotion_fail and emotion is not None:
            raise RuntimeError("fake tts 收到 emotion 就失败（测能力声明撒谎的降级）")
        return self._whole(text)

    async def stream_sentence(self, text: str, emotion=None,
                              speaker=None, section=None) -> AsyncIterator[bytes]:
        """把整句结果切成 N 片吐出来（模拟边合成边下发）。"""
        if self._stream_fail:
            raise RuntimeError("fake tts 流式配置为失败（测回落整句）")
        self.speakers.append(speaker)
        self.sections.append(section)
        data = self._whole(text)
        n = self._pieces
        step = max(1, -(-len(data) // n))       # ceil 除法
        for i in range(0, len(data), step):
            yield data[i:i + step]


def create(cfg: dict) -> FakeTtsProvider:
    return FakeTtsProvider(cfg)
