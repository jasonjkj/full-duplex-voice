"""openai_speech provider：OpenAI `/v1/audio/speech` 协议（独立协议，不是 chat 兼容壳）。

协议形状（与 `/v1/chat/completions` 完全不同，不合并）：
    POST {base_url}/audio/speech
    body: {"model": ..., "input": <文本>, "voice": <音色>, "response_format": "mp3"}
    返回：**裸音频字节**（不是 JSON / 不是 base64 信封）。

能力边界（契约 §三·七：能力声明的上限就是实现的上限）：
- `SPEAKER = True`：`voice` 是本协议原生字段，`speaker` 形参真读（`speaker or default`）。
- `STREAMING = False`：本协议一次返回整段音频，不做假流式。
- `EMOTION`：本协议**没有**情绪字段 → 明确不声明，连形参都不带。
"""
from __future__ import annotations

import aiohttp

from common import ConfigError, redact_secrets

#: 协议缺省值：全部可被 config 覆盖，代码里不绑定任何厂商。
DEFAULT_BASE_URL = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-4o-mini-tts"
DEFAULT_SPEAKER = "alloy"

#: `response_format` → 真实 MIME（引擎按它标格式，必须与协议承诺一致）。
#: `pcm` 协议固定 24kHz / 16-bit / 单声道 —— 客户端缺省假设即如此，
#: 这里把隐式契约写进 MIME，别让下游靠猜。
MIME_BY_FORMAT = {
    "mp3": "audio/mpeg",
    "wav": "audio/wav",
    "pcm": "audio/pcm;rate=24000;bits=16;ch=1",
    "opus": "audio/ogg",
    "aac": "audio/aac",
    "flac": "audio/flac",
}


def _is_unresolved(value) -> bool:
    """config 里的 `${VAR}` 未插值 / 空串 → 视为缺 key（fail-closed，不静默发空请求）。"""
    s = (value or "").strip()
    return not s or s.startswith("${")


class OpenAISpeechProvider:
    type = "openai_speech"

    #: 能力声明：本协议一次性返回整段音频（无分片），不假装流式。
    STREAMING = False

    #: 能力声明：`voice` 是协议原生参数，必须真读；此处刻意写 `True`（不是 None）。
    SPEAKER = True

    #: 语气能力：本协议没有情绪字段 → 明确不声明，入口也不带 `emotion` 形参。
    EMOTION = False

    #: 产出格式：缺省 mp3；config 换 response_format 时在实例上覆盖为对应真 MIME。
    MIME = "audio/mpeg"

    def __init__(self, cfg: dict):
        cfg = cfg or {}
        api_key = cfg.get("api_key")
        if _is_unresolved(api_key):
            raise ValueError(
                "tts provider openai_speech 缺 api_key：config 写 ${OPENAI_API_KEY} 且未解析/为空，"
                "拒绝装配（fail-closed，不发空鉴权请求）")
        self.api_key = str(api_key).strip()
        self.base_url = str(cfg.get("base_url") or DEFAULT_BASE_URL).rstrip("/")
        self.model = cfg.get("model") or DEFAULT_MODEL
        self.default_speaker = cfg.get("default_speaker") or DEFAULT_SPEAKER
        self.response_format = str(cfg.get("response_format") or "mp3").lower()
        if self.response_format not in MIME_BY_FORMAT:
            raise ConfigError(
                f"tts.providers.openai_speech.response_format 不支持 "
                f"{self.response_format!r}；可用取值：{' / '.join(MIME_BY_FORMAT)}")
        self.MIME = MIME_BY_FORMAT[self.response_format]

    @property
    def endpoint(self) -> str:
        """完整端点：base_url 是 API 根（…/v1），这里补协议路径。"""
        return f"{self.base_url}/audio/speech"

    def _payload(self, text: str, voice: str) -> dict:
        """请求体形状（可桩测）：四个字段缺一不可，不夹带厂商私有字段。"""
        return {
            "model": self.model,
            "input": text,
            "voice": voice,
            "response_format": self.response_format,
        }

    async def _post(self, payload: dict) -> bytes:
        """唯一出网点；单测用桩替换它即可验证请求体结构（不真调、不花钱）。"""
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        async with aiohttp.ClientSession() as session:
            async with session.post(self.endpoint, json=payload, headers=headers) as resp:
                if resp.status != 200:
                    detail = await resp.text()
                    raise RuntimeError(
                        f"openai_speech HTTP {resp.status}: "
                        f"{redact_secrets(detail, (self.api_key,))[:200]}")
                return await resp.read()

    async def synthesize(self, text: str, speaker=None) -> bytes:
        voice = speaker or self.default_speaker
        data = await self._post(self._payload(text, voice))
        if not data:
            raise RuntimeError("openai_speech 返回空音频")
        return data


def create(cfg: dict) -> OpenAISpeechProvider:
    return OpenAISpeechProvider(cfg)
