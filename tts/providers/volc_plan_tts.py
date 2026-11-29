"""volc_plan_tts provider（B 档：火山方舟 Agent Plan 语音合成）。

两条契约并存（调用方按 can_stream() 选路）：
- 整句：POST https://openspeech.bytedance.com/api/v3/plan/tts/unidirectional
  → 文本 → 完整 mp3 bytes（服务端返回的 chunk 在此聚合）。
- 流式：wss://openspeech.bytedance.com/api/v3/plan/tts/unidirectional/stream
  → 文本 → 逐音频分片 AsyncIterator[bytes]（边合成边下发，首片 ~0.5s）。

流式协议（实测 2026-10-31，与火山通用二进制帧协议一致）：
- 请求 = full client request（gzip + JSON，body 与整句接口一致）；
  **绝不能补发空 last 包**，一发服务端就不出音频。
- 响应：audio-only(0b1011) 是音频分片；full-server seq=351/152 表示收尾。
  payload 内层还有 UUID(36B)+u32长度 的封装，取音频要剥掉前 40 字节。
  flags 恒为 4、sequence 是消息类别不是序号，别拿它们排序或当结束标志。

鉴权：X-Api-Key = Agent Plan 专属 Key；X-Api-Resource-Id = seed-tts-2.0。
品牌参数（endpoint/resource_id/speaker）全部走 config，不硬编码。

**为什么缺省走 pcm 而不是 mp3**（2026-10-31 实测拍板，见 docs/pitfalls.md）：
mp3 分片被播放器逐片 decodeAudioData → 每片一次解码器重置 → 边界波形跳变出
click，且每片自带 padding 静音 → 听感「一字一卡 + 一字一个杂音」。
pcm 分片是原始采样、无帧结构、无编码器状态，可直接采样级拼接，边界零伪影。
实测代价：带宽 5.9×（48KB/s @24k，内网无感），首片延迟反而快 0.21s
（pcm 0.94s vs mp3 1.15s，因为不用等编码器攒帧）。
"""
from __future__ import annotations

import asyncio
import base64
import gzip
import json
import struct
import time
import uuid
from typing import AsyncIterator, Iterable

import aiohttp

DEFAULT_ENDPOINT = "https://openspeech.bytedance.com/api/v3/plan/tts/unidirectional"
DEFAULT_STREAM_ENDPOINT = (
    "wss://openspeech.bytedance.com/api/v3/plan/tts/unidirectional/stream")
#: 缺省音色（config 未写 `speaker` 时兜底）。与 config.yaml 默认保持一致。
DEFAULT_SPEAKER = "zh_female_kefunvsheng_uranus_bigtts"
OK_CODES = (0, 20000000)

# —— 流式二进制帧协议
PROTOCOL_VERSION = 0b0001
HEADER_SIZE_UNITS = 1
MSG_FULL_CLIENT = 0b0001
MSG_FULL_SERVER = 0b1001
MSG_AUDIO_SERVER = 0b1011
MSG_ERROR = 0b1111
PAYLOAD_PREFIX = 40          # UUID(36B) + u32 长度，剥掉才是音频
SEQ_COMPLETE = 351           # full-server：本句合成完成
SEQ_STREAM_END = 152         # full-server：流结束


from common.runlog import log as _log  # 统一落点：控制台 + .local/logs/voice.log


class JsonObjectScanner:
    """从 HTTP chunked / JSONL 字节流里增量切出完整 JSON 对象（按花括号配平）。

    服务端可能把一个对象拆到多个 chunk，也可能多个对象挤在一个 chunk，必须跨 chunk 配平。
    """

    def __init__(self):
        self._buf = ""

    def feed(self, text: str) -> list[dict]:
        self._buf += text
        out: list[dict] = []
        start = -1
        depth = 0
        in_str = False
        esc = False
        i = 0
        while i < len(self._buf):
            ch = self._buf[i]
            if start < 0:
                if ch == "{":
                    start, depth = i, 1
                i += 1
                continue
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            elif ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        out.append(json.loads(self._buf[start:i + 1]))
                    except Exception:
                        pass
                    self._buf = self._buf[i + 1:]
                    i = 0
                    start = -1
                    continue
            i += 1
        if start >= 0:
            self._buf = self._buf[start:]
        return out


def _frame_header(msg_type: int, flags: int, serialization: int, compression: int) -> bytes:
    return bytes([(PROTOCOL_VERSION << 4) | HEADER_SIZE_UNITS,
                  (msg_type << 4) | flags,
                  (serialization << 4) | compression,
                  0x00])


def build_stream_request(payload: dict) -> bytes:
    """full client request：JSON 序列化 + gzip（与 ASR 同一套帧格式）。"""
    body = gzip.compress(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    return _frame_header(MSG_FULL_CLIENT, 0, 1, 1) + struct.pack(">I", len(body)) + body


def parse_stream_frame(frame: bytes) -> tuple[int, int, bytes]:
    """解析服务端帧 → (消息类型, sequence, payload)。

    sequence 在火山 TTS 流式里是消息类别（350/351/152/352），不是序号。
    """
    if len(frame) < 4:
        return 0, 0, b""
    header_size = (frame[0] & 0x0F) * 4
    msg_type = frame[1] >> 4
    compression = frame[2] & 0x0F
    pos = header_size
    seq = 0
    if msg_type in (MSG_FULL_SERVER, MSG_AUDIO_SERVER, MSG_ERROR) and len(frame) >= pos + 8:
        seq = struct.unpack(">i", frame[pos:pos + 4])[0]
        pos += 8
    raw = frame[pos:]
    if compression == 1:
        try:
            raw = gzip.decompress(raw)
        except OSError:
            return msg_type, seq, b""
    return msg_type, seq, raw


def _decode_audio(objs: Iterable[dict]) -> bytes:
    """逐个 chunk 校验返回码并 base64 解码，拼接成整段音频。"""
    chunks: list[bytes] = []
    for obj in objs:
        code = obj.get("code")
        if code is not None and code not in OK_CODES:
            raise RuntimeError(f"volc tts 失败 code={code} message={obj.get('message')!r}")
        data = obj.get("data")
        if data:
            chunks.append(base64.b64decode(data))
    return b"".join(chunks)


class VolcPlanTtsProvider:
    type = "volc_plan_tts"

    #: 能力声明（框架读取）：本 provider **实现了**流式合成。
    #: 注意这是「会不会」，不是「要不要」——要不要由 config `stream: auto/on/off` 决定
    #: （见 common/stream_policy.py）。声明 True 不代表默认就走流式。
    STREAMING = True

    #: 语气能力声明（框架读取）：火山 TTS 2.0 靠 `additions.context_texts` 下「语音指令」
    #: 做对话式合成 —— 官方示例就是「你可以用特别特别痛心的语气说话吗？」。
    #:
    #: 2026-11-01 真机校对（同一句 20 字，pcm 24k，字节数 ∝ 时长）：
    #:   baseline(无指令) 3.01s / tender 指令 3.19s(+6.2%) / fierce 指令 3.20s(+6.4%)
    #:   → 字段确实被上游消费，韵律随指令改变（非摆设）。故从 "none" 改为 "param"。
    #: 映射值（各家术语）在 config `emotion.maps.volc-plan-tts`，是**中文自然语言指令**，
    #: 不是枚举，所以这里不设 `values` 白名单 —— 设了反而挡住合法指令。
    #: 注意 context_texts **只有第一个值生效**，且该字段文本不参与计费。
    EMOTION = "param"

    #: 音色能力声明（框架读取）：本 provider 支持**按连接换音色**
    #: （`synthesize(..., speaker=...)` / `stream_sentence(..., speaker=...)`）。
    #: 不声明这个属性的环（edge / voice-alt）在兜底时会被静默跳过音色覆盖，
    #: 绝不因为塞了没这个参数的 kw 而被判链环失败。
    SPEAKER = True

    #: 段落能力声明（框架读取）：本 provider 支持**跨请求段落 id**
    #: （`additions.section_id`）。我们每句一次请求，官方专为「同一段分多次请求」
    #: 设计该字段 —— 同一轮的所有句子带同一个 id，服务端据此保持语气连贯。
    #: 不声明这个属性的环兜底时静默忽略（它们没有这个概念）。
    SECTION = True

    #: 产出格式声明（框架读取，经 engine → pipeline → session 透传到下行帧头 mime）。
    #: 缺省 mp3；config `format: pcm` 时自动切成 `audio/pcm;rate=<sr>;bits=16;ch=1`。
    #: 格式参数内联进 mime 而不是新增头字段：这是「这段音频是什么」的一部分，
    #: 跟 mime 天生一体，前端一次解析完，协议不必为 PCM 单开字段。
    #: 刻意不 import audio 域常量——跨域顶层 import 违反铁律 4，且会让
    #: 「谁产出音频」反过来依赖「谁播放音频」，方向反了。
    MIME = "audio/mpeg"

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self._session: aiohttp.ClientSession | None = None
        self._stream_endpoint = str(cfg.get("stream_endpoint") or DEFAULT_STREAM_ENDPOINT)
        fmt = str(cfg.get("format", "mp3")).lower()
        sr = int(cfg.get("sample_rate", 24000) or 24000)
        if fmt == "pcm":
            self.MIME = f"audio/pcm;rate={sr};bits=16;ch=1"
        elif fmt == "wav":
            self.MIME = "audio/wav"

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()

    def _payload(self, text: str, emotion: str | None = None,
                 speaker: str | None = None, section: str | None = None) -> dict:
        """构造 req_params。

        emotion 不是枚举而是**自然语言语音指令**，落地位置是
        `req_params.additions.context_texts`（列表，只有第一项生效）。

        speaker：按连接覆盖的音色（voice_type）；None = 用 config 的 `speaker`
        或模块缺省。调用方（engine）只在声明了 SPEAKER 能力时才传。

        section：本轮跨句段落 id，落地 `req_params.additions.section_id`。
        同一轮的每句共用同一个 id，服务端据此保持整段语气连贯；None = 不发。

        音量 / 音调取 config（缺省 0 = **不发**，请求体与改造前逐字节一致）：
        `loudness_rate` → `audio_params.loudness_rate`（[-50,100]）；
        `post_process.pitch` → `additions.post_process.pitch`（[-12,12]，
        本链路没有 pitch_rate，音调只能走 post_process）。

        config 里的 `additions` 允许两种写法（dict 或已转义的 json 字符串），
        两种都要能把上述字段塞进去；字符串写法解析失败时**放弃注入**而不是改坏
        原有请求体 —— 宁可平念，也不能把一次合法合成变成 400。
        """
        cfg = self.cfg
        additions = cfg.get("additions") or {"disable_markdown_filter": True}
        # 需要注入 additions 的字段（两种写法共用一份）
        extra: dict = {}
        if emotion:
            extra["context_texts"] = [str(emotion)]
        if section:
            extra["section_id"] = str(section)
        pp = cfg.get("post_process")
        pitch = pp.get("pitch") if isinstance(pp, dict) else None
        if pitch:                       # 0/None = 不发，缺省行为零变化
            extra["post_process"] = {"pitch": int(pitch)}
        if isinstance(additions, dict):
            payload_additions = dict(additions)
            payload_additions.update(extra)
            additions = json.dumps(payload_additions, ensure_ascii=False)
        elif isinstance(additions, str) and extra:
            try:
                obj = json.loads(additions)
            except ValueError:
                obj = None
            if isinstance(obj, dict):
                obj.update(extra)
                additions = json.dumps(obj, ensure_ascii=False)
        audio_params = {
            "format": str(cfg.get("format", "mp3")),
            "sample_rate": int(cfg.get("sample_rate", 24000)),
            "speech_rate": int(cfg.get("speech_rate", 0)),
        }
        loudness = cfg.get("loudness_rate")
        if loudness:                    # 0/None = 不发
            audio_params["loudness_rate"] = int(loudness)
        return {
            "user": {"uid": str(cfg.get("uid", "doubao-voice"))},
            "req_params": {
                "text": text,
                "speaker": str(speaker or cfg.get("speaker") or DEFAULT_SPEAKER),
                "audio_params": audio_params,
                "additions": additions,
            },
        }

    # ------------------------------------------------------------ 流式合成
    def can_stream(self) -> bool:
        """**老接口，保留兼容**：等价于能力声明。

        框架已改为「能力声明 STREAMING + config 策略 stream: auto/on/off」两段式
        （见 common/stream_policy.py）。本方法仅为老调用方保留；
        新代码别用它判断「要不要走流式」——那是策略的事，不是 provider 的事。
        """
        return True

    def _ws_headers(self) -> dict:
        return {
            "X-Api-Key": self.cfg.get("api_key") or "",
            "X-Api-Resource-Id": str(self.cfg.get("resource_id", "seed-tts-2.0")),
            "X-Api-Request-Id": str(uuid.uuid4()),
        }

    async def stream_sentence(self, text: str, emotion: str | None = None,
                              speaker: str | None = None,
                              section: str | None = None) -> AsyncIterator[bytes]:
        """逐音频分片 yield（边合成边产出）；任何失败一律抛，由 engine 落下一环。

        注意：请求发完就只读，**不要补发空 last 包**（实测一发服务端就不出音频）。
        speaker = 按连接覆盖的音色（None = config 默认）。
        section = 本轮跨句段落 id（None = 不发 section_id）。
        """
        api_key = self.cfg.get("api_key") or ""
        if not api_key:
            raise RuntimeError("volc_plan_tts 缺 api_key（检查 ${ARK_AGENTPLAN_API_KEY} 是否注入）")
        session = await self._get_session()
        timeout = float(self.cfg.get("timeout_s", 20))
        t = time.time()
        n = 0
        total = 0
        first_at: float | None = None
        async with session.ws_connect(self._stream_endpoint, headers=self._ws_headers(),
                                      timeout=min(10.0, timeout)) as ws:
            await ws.send_bytes(
                build_stream_request(self._payload(text, emotion, speaker, section)))
            while True:
                left = timeout - (time.time() - t)
                if left <= 0:
                    raise TimeoutError(f"volc tts 流式超时（{timeout}s）")
                msg = await asyncio.wait_for(ws.receive(), left)
                if msg.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED,
                                aiohttp.WSMsgType.ERROR):
                    break
                if msg.type != aiohttp.WSMsgType.BINARY:
                    continue
                mtype, seq, raw = parse_stream_frame(msg.data)
                if mtype == MSG_ERROR:
                    raise RuntimeError(f"volc tts 流式错误帧: {raw[:120]!r}")
                if mtype == MSG_AUDIO_SERVER:
                    body = raw[PAYLOAD_PREFIX:] if len(raw) > PAYLOAD_PREFIX else b""
                    if body:
                        n += 1
                        total += len(body)
                        if first_at is None:
                            first_at = time.time() - t
                        yield body
                elif mtype == MSG_FULL_SERVER and seq in (SEQ_COMPLETE, SEQ_STREAM_END):
                    break
        if n == 0:
            raise RuntimeError("volc tts 流式返回空音频")
        _log(f"[tts] volc-stream {len(text)}字 -> {n}片/{total}B "
             f"(首片 {first_at:.2f}s, 总 {time.time() - t:.2f}s)")

    async def synthesize(self, text: str, emotion: str | None = None,
                         speaker: str | None = None,
                         section: str | None = None) -> bytes:
        cfg = self.cfg
        api_key = cfg.get("api_key") or ""
        if not api_key:
            raise RuntimeError("volc_plan_tts 缺 api_key（检查 ${VOLC_PLAN_API_KEY} 是否注入）")
        endpoint = str(cfg.get("endpoint") or DEFAULT_ENDPOINT)
        headers = {
            "X-Api-Key": api_key,
            "X-Api-Resource-Id": str(cfg.get("resource_id", "seed-tts-2.0")),
            "X-Api-Request-Id": str(uuid.uuid4()),
            "Content-Type": "application/json",
        }
        timeout = aiohttp.ClientTimeout(total=float(cfg.get("timeout_s", 20)))
        scanner = JsonObjectScanner()
        t = time.time()
        session = await self._get_session()
        objs: list[dict] = []
        async with session.post(endpoint,
                                json=self._payload(text, emotion, speaker, section),
                                headers=headers, timeout=timeout) as r:
            if r.status != 200:
                body = (await r.text())[:300]
                raise RuntimeError(f"volc tts 上游 {r.status}: {body}")
            async for raw in r.content.iter_any():
                objs.extend(scanner.feed(raw.decode("utf-8", errors="ignore")))
        objs.extend(scanner.feed("\n"))
        audio = _decode_audio(objs)
        if not audio:
            raise RuntimeError("volc tts 返回空音频")
        _log(f"[tts] volc-plan {len(text)}字 -> {len(audio)}B ({time.time() - t:.2f}s)")
        return audio


def create(cfg: dict) -> VolcPlanTtsProvider:
    return VolcPlanTtsProvider(cfg)
