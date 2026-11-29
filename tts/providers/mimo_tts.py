"""mimo_tts provider：小米 MiMo TTS（OpenAI 兼容 **chat** 协议，音频在响应里 base64 返回）。

协议形状（与 `openai_speech` 的 `/v1/audio/speech` 不同，不合并）：
    POST {base_url}/chat/completions
    body: {
      "model": "mimo-v2.5-tts",
      "messages": [{"role": "user", "content": <风格指令>},
                   {"role": "assistant", "content": <要念的文本>}],
      "audio": {"format": "mp3", "voice": "Chloe"}
    }
    返回：JSON → `choices[0].message.audio.data`（base64）→ 解码成裸字节。

能力边界（契约 §三·七）：
- `SPEAKER = True`：`voice` 是 `audio` 对象里的原生字段，`speaker` 形参真读。
- `STREAMING = False`：协议一次返回整段音频，不做假流式。
- `EMOTION`：真源仓 `voice_alt/mimo_provider.py` 的 docstring 声称支持 emotion，
  但函数体根本没读该形参 —— 那种「声明了不读」是不诚实的。本 provider 选择**不声明**，
  因此也不带 `emotion` 形参；风格只走 config 的静态 `style`（协议里的 user 消息）。
"""
from __future__ import annotations

import base64
import json

import aiohttp

from common import ConfigError, redact_secrets

#: 协议缺省值：全部可被 config 覆盖。
DEFAULT_BASE_URL = "https://api.xiaomimimo.com/v1"
DEFAULT_MODEL = "mimo-v2.5-tts"
DEFAULT_SPEAKER = "Chloe"
DEFAULT_STYLE = "自然、亲切、像朋友聊天"

#: `audio.format` → 真实 MIME（协议支持 mp3/wav/ogg/aac/opus）。
MIME_BY_FORMAT = {
    "mp3": "audio/mpeg",
    "wav": "audio/wav",
    "ogg": "audio/ogg",
    "aac": "audio/aac",
    "opus": "audio/ogg",
}

#: 已核实的音色白名单。核实时间 2026-11-05，核实方式：真调上游，从 400 `Unknown voice`
#: 错误体的 `Available voices` 列表取原文。真源仓 voice_alt 的旧 `VOICES` 表已过时
#: （其中的 Adam / Emma / Noah 实测均被 400 拒绝）。
VERIFIED_SPEAKERS = (
    "mimo_default", "冰糖", "茉莉", "苏打", "白桦", "Mia", "Chloe", "Milo", "Dean",
)


def _is_unresolved(value) -> bool:
    """config 里的 `${VAR}` 未插值 / 空串 → 视为缺 key（fail-closed）。"""
    s = (value or "").strip()
    return not s or s.startswith("${")


def _validated_speakers(raw) -> dict[str, str]:
    """装配期形状校验：`speakers:` 必须是「非空字符串键 → 非空字符串值」的 mapping。

    YAML 写成列表会得到 `dictionary update sequence element #0 has length …` 这种裸异常；
    值写成数字则会被白名单误报成「未核实音色」。两者都在这里翻译成人话。
    """
    path = "tts.providers.mimo_tts.speakers"
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigError(
            f"{path} 必须是 mapping（键=客户端菜单值，值=上游 voice 名），"
            f"现在读到 {type(raw).__name__}: {raw!r}；"
            "YAML 请写成每行 `键: 值`，不要写成 `- 列表项`")
    table: dict[str, str] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not key.strip():
            raise ConfigError(
                f"{path} 的键必须是非空字符串（读到的键: {key!r}）")
        if not isinstance(value, str) or not value.strip():
            raise ConfigError(
                f"{path}.{key} 的值必须是非空字符串（读到的值: {value!r}）")
        table[key] = value
    return table


class MiMoTtsProvider:
    type = "mimo_tts"

    #: 能力声明：chat 协议一次性返回整段音频，不做假流式。
    STREAMING = False

    #: 能力声明：`audio.voice` 是协议原生字段，`speaker` 形参真读。
    SPEAKER = True

    #: 明确不声明语气能力：本 provider 不读 emotion，也不带该形参。
    #: 用 `False`（不是字符串 `"none"`）——旧契约测试按真值判断，"none" 会被当成「已声明」。
    EMOTION = False

    #: 产出格式：缺省 mp3；config 换 format 时在实例上覆盖为对应真 MIME。
    MIME = "audio/mpeg"

    def __init__(self, cfg: dict):
        cfg = cfg or {}
        api_key = cfg.get("api_key")
        if _is_unresolved(api_key):
            raise ValueError(
                "tts provider mimo_tts 缺 api_key：config 写 ${MIMO_API_KEY} 且未解析/为空，"
                "拒绝装配（fail-closed，不发空鉴权请求）")
        self.api_key = str(api_key).strip()
        self.base_url = str(cfg.get("base_url") or DEFAULT_BASE_URL).rstrip("/")
        self.model = cfg.get("model") or DEFAULT_MODEL
        self.default_speaker = cfg.get("default_speaker") or DEFAULT_SPEAKER
        self.style = cfg.get("style") or DEFAULT_STYLE
        self.audio_format = str(cfg.get("format") or "mp3").lower()
        if self.audio_format not in MIME_BY_FORMAT:
            raise ConfigError(
                f"tts.providers.mimo_tts.format 不支持 {self.audio_format!r}；"
                f"可用取值：{' / '.join(MIME_BY_FORMAT)}")
        #: 预置音色表（config `speakers:`）：键=客户端下拉值，值=API 的 voice。
        #: 装配期先做形状校验，再做白名单校验（见 `_validate_speakers`）。
        self.speakers = _validated_speakers(cfg.get("speakers"))
        self._validate_speakers()
        self.MIME = MIME_BY_FORMAT[self.audio_format]

    def _validate_speakers(self) -> None:
        """离线防线：config 里的音色必须 ⊆ 已核实白名单，否则上游会 400。

        不联网、零额外调用；目的是让「抄旧 VOICES 表」在装配期就红，而不是用户选了才炸。
        """
        unknown = sorted({str(k) for k in self.speakers
                          if str(k) not in VERIFIED_SPEAKERS}
                         | {str(v) for v in self.speakers.values()
                            if str(v) not in VERIFIED_SPEAKERS})
        if unknown:
            raise ValueError(
                f"tts provider mimo_tts 的 speakers 含未核实音色 {unknown}："
                f"上游会 400 Unknown voice；可用白名单见 VERIFIED_SPEAKERS")
        if str(self.default_speaker) not in VERIFIED_SPEAKERS:
            raise ValueError(
                f"tts provider mimo_tts 的 default_speaker {self.default_speaker!r} 不在"
                f"已核实白名单 VERIFIED_SPEAKERS 中（上游会 400 Unknown voice）")
        if self.speakers and str(self.default_speaker) not in self.speakers:
            raise ValueError(
                f"tts provider mimo_tts 的 default_speaker {self.default_speaker!r} "
                f"不在 config 的 speakers 表内（下发菜单里选不到默认音色）")

    @property
    def endpoint(self) -> str:
        """完整端点：base_url 是 API 根（…/v1），这里补 chat 协议路径。"""
        return f"{self.base_url}/chat/completions"

    def _payload(self, text: str, voice: str) -> dict:
        """请求体形状（可桩测）：风格指令 + 朗读文本 + 音频参数。"""
        return {
            "model": self.model,
            "messages": [
                {"role": "user", "content": self.style},
                {"role": "assistant", "content": text},
            ],
            "audio": {"format": self.audio_format, "voice": voice},
        }

    async def _request(self, payload: dict) -> dict:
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
                        f"mimo_tts HTTP {resp.status}: "
                        f"{redact_secrets(detail, (self.api_key,))[:200]}")
                return await resp.json()

    @staticmethod
    def _extract_audio(reply: dict) -> str:
        """从 chat 响应里取 base64 音频；形状不对就抛，不静默返回空 bytes。"""
        try:
            b64 = reply["choices"][0]["message"]["audio"]["data"]
        except (KeyError, IndexError, TypeError) as e:
            raise RuntimeError(f"mimo_tts 响应缺 audio.data: {e}") from e
        if not b64:
            raise RuntimeError("mimo_tts 响应 audio.data 为空")
        return b64

    async def synthesize(self, text: str, speaker=None) -> bytes:
        voice = speaker or self.default_speaker
        reply = await self._request(self._payload(text, voice))
        raw = base64.b64decode(self._extract_audio(reply))
        if not raw:
            raise RuntimeError("mimo_tts 返回空音频")
        return raw


def create(cfg: dict) -> MiMoTtsProvider:
    return MiMoTtsProvider(cfg)
