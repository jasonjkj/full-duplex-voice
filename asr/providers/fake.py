"""fake asr provider（e2e/单测专用）：即时 ready，返回配置文本。

配置：
- `text: "..."`        转写结果
- `confidence: -0.5`   置信度（测置信度闸）
- `streaming: true`    声明具备流式能力（测「有流式能力时引擎确实走流式」）
- `emotion: "HAPPY"`   模拟模型自带情绪标签（情绪透传测试用，缺省 = 没有）
- `event: "Speech"`    模拟模型自带音频事件标签（同上）
"""
from __future__ import annotations


class _FakeStream:
    """流式会话句柄（测试用最小实现，接口与真 provider 一致）。"""

    __slots__ = ("text", "nbytes", "closed", "final")

    def __init__(self, text: str):
        self.text = text          # 已"识别"到的累计文本
        self.nbytes = 0           # 收到的音频字节数（进度契约）
        self.closed = False
        self.final = False


class FakeAsrProvider:
    name = "fake"

    #: 能力声明（框架读取）。**None = 「看配置」**，框架转问 streaming_capable()。
    STREAMING = None

    def __init__(self, cfg: dict):
        cfg = cfg or {}
        self.text = cfg.get("text", "测试识别")
        self.confidence = cfg.get("confidence")  # 可选：置信度闸测试用
        self.emotion = cfg.get("emotion")        # 可选：模拟模型自带情绪标签
        self.audio_event = cfg.get("event")      # 可选：模拟模型自带音频事件标签
        self.last_prompt: str | None = None      # 记录收到的偏置 prompt（测试断言用）
        self._state = "warming"
        self._streaming = bool(cfg.get("streaming", False))

    def state(self) -> str:
        return self._state

    def warmup_sync(self):
        self._state = "ready"

    # ------------------------------------------------------------ 流式能力（可选）
    def streaming_capable(self) -> bool:
        """能力依赖配置 → 用方法声明（框架 detect_capability 优先读它）。"""
        return self._streaming

    async def open_stream(self):
        return _FakeStream(self.text)

    async def feed_stream(self, handle, pcm: bytes):
        handle.nbytes += len(pcm)

    async def drain_stream(self, handle) -> str:
        return handle.text

    async def finish_stream(self, handle) -> str:
        handle.final = True
        handle.closed = True
        return handle.text

    async def finish_stream_with_meta(self, handle) -> tuple[str, dict | None]:
        """加法接口：流式也能带出情绪（与 volc 同签名，引擎按 hasattr 探测）。"""
        handle.final = True
        handle.closed = True
        return handle.text, {"emotion": self.emotion, "event": self.audio_event}

    async def abort_stream(self, handle):
        handle.closed = True

    # ------------------------------------------------------------ 整句
    def transcribe_meta_sync(self, pcm: bytes, prompt: str | None = None
                             ) -> tuple[str, float | None, dict | None]:
        """加法接口：既有 `transcribe_detail_sync` 契约不变，这里多带一层元信息。"""
        self.last_prompt = prompt
        return self.text, self.confidence, {"emotion": self.emotion, "event": self.audio_event}

    def transcribe_detail_sync(self, pcm: bytes, prompt: str | None = None) -> tuple[str, float | None]:
        self.last_prompt = prompt
        return self.text, self.confidence

    def transcribe_sync(self, pcm: bytes, prompt: str | None = None) -> str:
        self.last_prompt = prompt
        return self.text


def create(cfg: dict) -> FakeAsrProvider:
    return FakeAsrProvider(cfg)
