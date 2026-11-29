"""edge-direct provider（独立兜底）：不经过 voice_alt，防包级故障。"""
from __future__ import annotations


class EdgeDirectProvider:
    type = "edge_tts"

    #: 能力声明（框架读取）：只做整句聚合（内部虽按 chunk 收，但这里聚合后一次返回）。
    #: 想让它也走流式分片，就实现 stream_sentence() 并把这里改成 True——
    #: 引擎零改动，config 也不用动（策略 auto 会自动优先流式）。
    STREAMING = False

    #: 语气能力声明（框架读取）：**接受 emotion 形参**，值形如 {"rate": "+20%", "pitch": "+15Hz"}。
    #: edge_tts 的 Communicate 只认 rate/volume/pitch 三键（Python API 无 style 形参，
    #: SSML 也不直通——它内部会 escape 文本），所以 `params` 白名单就这三项：
    #: 映射表里写别的键会被裁决层丢弃，不会塞进请求。
    EMOTION = {"mode": "param", "params": ["rate", "pitch", "volume"]}

    #: 音色能力声明（框架读取）：edge_tts 的 Communicate 原生支持换 voice，
    #: `speaker` 形参真读；`speaker=None` 回落到 config `voice`（默认 Xiaoxiao，保持不变）。
    SPEAKER = True

    #: 产出格式声明（框架读取）：edge-tts 固定出 mp3。
    MIME = "audio/mpeg"

    def __init__(self, cfg: dict):
        self.voice = cfg.get("voice", "zh-CN-XiaoxiaoNeural")
        self.rate = cfg.get("rate")
        self.pitch = cfg.get("pitch")
        self.volume = cfg.get("volume")
        #: 本环自己的音色表（config `speakers:`，键=菜单值、值=edge voice 名）。
        #: 换音色只认这张表 + 默认 `voice`；表外的值（如火山 voice_type）回落默认音色。
        table = cfg.get("speakers")
        self.speakers = ({str(k): str(v) for k, v in table.items()}
                         if isinstance(table, dict) else {})
        self._voices = {self.voice, *self.speakers.keys(), *self.speakers.values()}

    def _voice_of(self, speaker) -> str:
        """把 `speaker` 落到本环认识的 voice 名。

        判据「降级只减不增」：外来命名空间（火山的 voice_type）不许让整句失败，
        回落 config `voice` 照常出声即可（最坏只是换音色没生效）。
        """
        if not speaker:
            return self.voice
        s = str(speaker)
        if s in self.speakers:
            return self.speakers[s]        # 菜单键 → 本环 voice
        if s in self._voices:
            return s                       # 已是本环 voice
        return self.voice                  # 外来值：回落默认音色，不抛错

    def _prosody(self, emotion) -> dict:
        """emotion（dict）→ Communicate 的 rate/pitch/volume 形参。

        只取白名单内的键；无情绪 → 回落到 config 的静态值（也就是改造前的行为）。
        """
        out = {}
        for k in ("rate", "pitch", "volume"):
            v = None
            if isinstance(emotion, dict):
                v = emotion.get(k)
            if v is None:
                v = getattr(self, k, None)
            if v is not None:
                out[k] = str(v)
        return out

    async def synthesize(self, text: str, emotion=None, speaker=None) -> bytes:
        import edge_tts  # 延迟加载
        voice = self._voice_of(speaker)        # None → Xiaoxiao（改造前行为）
        communicate = edge_tts.Communicate(text, voice, **self._prosody(emotion))
        chunks: list[bytes] = []
        async for chunk in communicate.stream():
            if chunk.get("type") == "audio":
                chunks.append(chunk["data"])
        data = b"".join(chunks)
        if not data:
            raise RuntimeError("edge_tts 返回空音频")
        return data


def create(cfg: dict) -> EdgeDirectProvider:
    return EdgeDirectProvider(cfg)
