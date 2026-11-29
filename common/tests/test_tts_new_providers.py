"""新增 TTS provider 的落地验证（本轮：openai_speech / mimo_tts / edge-direct 音色参数化）。

契约的静态诚实性由 `test_provider_contract.py` 自动判定；本文件只补**静态判不了**的部分：
- 请求体结构（model / input / voice / response_format / messages / audio）—— 用桩替换出网点，
  **不真调上游、不花钱**；
- `create(cfg)` 能成功调用并返回裸 bytes；
- 引擎能按 type 发现新 provider（装配链出现该 type）；
- edge-direct 默认音色仍是 Xiaoxiao（本轮改动后不许漂）。
"""
from __future__ import annotations

import asyncio
import base64
import sys
import types
from pathlib import Path

import pytest
import yaml

from common import ConfigError
from tts.core.engine import TtsEngine, _resolve_module
from tts.providers import edge_direct, mimo_tts, openai_speech


def _run(coro):
    return asyncio.run(coro)


def _stub_edge(monkeypatch) -> dict:
    """把 edge_tts.Communicate 换成记录入参的桩（不真连微软、不花钱）。"""
    seen: dict = {}

    class Communicate:
        def __init__(self, text, voice, **kw):
            seen.update(text=text, voice=voice, kw=kw)

        async def stream(self):
            yield {"type": "audio", "data": b"\xff\xfb\x90\x00OK"}

    mod = types.ModuleType("edge_tts")
    mod.Communicate = Communicate
    monkeypatch.setitem(sys.modules, "edge_tts", mod)
    return seen


# ---------------------------------------------------------------- edge-direct
def test_edge_direct_speaker_none_keeps_xiaoxiao_default():
    """判据 3 的回归钉子：加 speaker 形参后，默认音色仍是 zh-CN-XiaoxiaoNeural。"""
    prov = edge_direct.create({})
    assert prov.voice == "zh-CN-XiaoxiaoNeural"
    assert prov.SPEAKER is True


def test_edge_direct_none_speaker_actually_uses_default_voice(monkeypatch):
    """`speaker=None` 时 Communicates 收到的就是配置里的 voice（不是空/外来值）。"""
    seen = _stub_edge(monkeypatch)
    prov = edge_direct.create({"voice": "zh-CN-XiaoxiaoNeural"})
    data = _run(prov.synthesize("你好"))
    assert data.startswith(b"\xff\xfb")
    assert seen["voice"] == "zh-CN-XiaoxiaoNeural"


def test_edge_direct_own_speaker_really_switches_voice(monkeypatch):
    """合法音色（本 provider 自己表里的值）→ 真的换 voice。"""
    seen = _stub_edge(monkeypatch)
    prov = edge_direct.create({
        "voice": "zh-CN-XiaoxiaoNeural",
        "speakers": {"yunxi": "zh-CN-YunxiNeural"},
    })
    _run(prov.synthesize("你好", speaker="zh-CN-YunxiNeural"))
    assert seen["voice"] == "zh-CN-YunxiNeural"
    _run(prov.synthesize("你好", speaker="yunxi"))     # 菜单键也认
    assert seen["voice"] == "zh-CN-YunxiNeural"


def test_edge_direct_foreign_speaker_falls_back_instead_of_failing(monkeypatch):
    """外来音色（火山 voice_type）→ 回落 self.voice，不抛错、不降级到 voice-alt。"""
    seen = _stub_edge(monkeypatch)
    prov = edge_direct.create({"voice": "zh-CN-XiaoxiaoNeural"})
    data = _run(prov.synthesize("你好", speaker="zh_female_vv_uranus_bigtts"))
    assert data.startswith(b"\xff\xfb")                 # 照常出声
    assert seen["voice"] == "zh-CN-XiaoxiaoNeural"      # 用的还是自己的默认音色


# ---------------------------------------------------------------- openai_speech
def test_openai_speech_payload_shape_and_bytes(monkeypatch):
    """`/v1/audio/speech` 请求体四字段齐全；返回裸 bytes；speaker 真被消费。"""
    prov = openai_speech.create({
        "api_key": "test-key",
        "model": "gpt-4o-mini-tts",
        "default_speaker": "nova",
        "response_format": "mp3",
    })
    seen: list[dict] = []

    async def fake_post(payload: dict) -> bytes:
        seen.append(dict(payload))
        return b"ID3\x03\x00FAKE-SPEECH"

    monkeypatch.setattr(prov, "_post", fake_post)
    data = _run(prov.synthesize("你好呀"))
    assert data.startswith(b"ID3")
    assert seen[-1] == {
        "model": "gpt-4o-mini-tts",
        "input": "你好呀",
        "voice": "nova",              # speaker=None → default_speaker
        "response_format": "mp3",
    }

    _run(prov.synthesize("换音色", speaker="alloy"))
    assert seen[-1]["voice"] == "alloy"   # 声明 SPEAKER ⇒ 形参真读
    assert seen[-1]["input"] == "换音色"


def test_openai_speech_mime_follows_response_format():
    assert openai_speech.create({"api_key": "k"}).MIME == "audio/mpeg"
    assert openai_speech.create(
        {"api_key": "k", "response_format": "wav"}).MIME == "audio/wav"


@pytest.mark.parametrize("cfg", [
    {},
    {"api_key": ""},
    {"api_key": "${OPENAI_API_KEY:-}"},      # env 未插值的占位符
])
def test_openai_speech_fails_closed_without_key(cfg):
    with pytest.raises(ValueError, match="api_key"):
        openai_speech.create(cfg)


# ---------------------------------------------------------------- mimo_tts
def test_mimo_tts_payload_shape_and_decoded_bytes(monkeypatch):
    """chat 协议形状：messages(user=风格, assistant=正文) + audio(format/voice) → base64 解码。"""
    prov = mimo_tts.create({
        "api_key": "test-key",
        "model": "mimo-v2.5-tts",
        "default_speaker": "Chloe",
        "style": "自然、亲切",
        "format": "mp3",
    })
    seen: list[dict] = []

    async def fake_request(payload: dict) -> dict:
        seen.append(dict(payload))
        raw = b"FAKE-MIMO-MP3"
        return {"choices": [{"message": {"audio": {
            "data": base64.b64encode(raw).decode("ascii")}}}]}

    monkeypatch.setattr(prov, "_request", fake_request)
    data = _run(prov.synthesize("今天天气真好"))
    assert data == b"FAKE-MIMO-MP3"
    assert seen[-1] == {
        "model": "mimo-v2.5-tts",
        "messages": [
            {"role": "user", "content": "自然、亲切"},
            {"role": "assistant", "content": "今天天气真好"},
        ],
        "audio": {"format": "mp3", "voice": "Chloe"},
    }

    _run(prov.synthesize("换音色", speaker="Adam"))
    assert seen[-1]["audio"]["voice"] == "Adam"    # speaker 真读
    assert seen[-1]["messages"][1]["content"] == "换音色"


def test_mimo_tts_mime_and_defaults():
    prov = mimo_tts.create({
        "api_key": "test-key",
        "speakers": {"mimo_default": "mimo_default", "冰糖": "冰糖",
                     "Mia": "Mia", "Chloe": "Chloe"},
    })
    assert prov.default_speaker == "Chloe"
    assert prov.MIME == "audio/mpeg"
    assert set(prov.speakers) == {"mimo_default", "冰糖", "Mia", "Chloe"}


def test_mimo_tts_rejects_unverified_speaker_and_names_it():
    """旧 VOICES 表的 Adam 必须被离线防线拦下，且报错点名。"""
    with pytest.raises(ValueError, match="Adam"):
        mimo_tts.create({
            "api_key": "test-key",
            "speakers": {"Chloe": "Chloe", "Adam": "Adam"},
        })


def test_mimo_tts_default_speaker_must_be_verified_and_listed():
    with pytest.raises(ValueError, match="default_speaker"):
        mimo_tts.create({"api_key": "test-key", "default_speaker": "Adam"})
    with pytest.raises(ValueError, match="不在 config 的 speakers 表内"):
        mimo_tts.create({
            "api_key": "test-key",
            "default_speaker": "Chloe",
            "speakers": {"Mia": "Mia", "冰糖": "冰糖"},
        })


def test_config_mimo_speakers_are_verified():
    """config.yaml 里写死的音色必须 ⊆ 模块白名单，且默认音色在下发表内。

    不联网：直接读仓根 config.yaml，用桩 key 过 fail-closed 后走装配期校验。
    """
    root = Path(__file__).resolve().parents[2]
    cfg = yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8"))
    entry = dict(cfg["tts"]["providers"]["mimo_tts"])
    entry["api_key"] = "test-key"        # 占位，非真实 key；只为通过缺 key 的 fail-closed
    prov = mimo_tts.create(entry)
    verified = set(mimo_tts.VERIFIED_SPEAKERS)
    assert set(prov.speakers) <= verified
    assert set(prov.speakers.values()) <= verified
    assert prov.default_speaker in prov.speakers


@pytest.mark.parametrize("cfg", [
    {},
    {"api_key": ""},
    {"api_key": "${MIMO_API_KEY:-}"},
])
def test_mimo_tts_fails_closed_without_key(cfg):
    with pytest.raises(ValueError, match="api_key"):
        mimo_tts.create(cfg)


# ---------------------------------------------------------------- 装配期形状校验
@pytest.mark.parametrize("speakers", [
    ["Chloe", "Mia"],                 # YAML 写成列表：旧实现报 dictionary update sequence…
    {"Chloe": 123},                   # 值不是字符串
    {123: "Chloe"},                   # 键不是字符串
    {"Chloe": ""},                    # 值为空
    {"": "Chloe"},                    # 键为空
])
def test_mimo_tts_rejects_bad_speakers_shape_with_config_error(speakers):
    """形状错必须抛 ConfigError 并点名 speakers（不再漏出裸 Python 异常/误报白名单）。"""
    with pytest.raises(ConfigError, match="tts.providers.mimo_tts.speakers"):
        mimo_tts.create({
            "api_key": "test-key",
            "default_speaker": "Chloe",
            "speakers": speakers,
        })


@pytest.mark.parametrize("provider,key,bad,good", [
    (openai_speech, "response_format", "mp3u", ["mp3", "wav", "pcm", "opus", "aac", "flac"]),
    (mimo_tts, "format", "flac", ["mp3", "wav", "ogg", "aac", "opus"]),
])
def test_tts_provider_rejects_unknown_format_at_assembly(provider, key, bad, good):
    """未知 format 不许静默按 audio/mpeg —— 装配期 fail-closed 并列出支持的取值。"""
    cfg = {"api_key": "test-key", key: bad}
    with pytest.raises(ConfigError) as e:
        provider.create(cfg)
    msg = str(e.value)
    assert key in msg and bad in msg
    assert all(fmt in msg for fmt in good)


# ---------------------------------------------------------------- 错误体脱敏
@pytest.mark.parametrize("provider,key", [
    (openai_speech, "response_format"),
    (mimo_tts, "format"),
])
def test_upstream_error_body_does_not_echo_api_key(provider, key, monkeypatch):
    """上游 4xx 回显 key 时，异常文本必须脱敏（日志/报错不得带出 key）。"""
    secret = "sk-live-ABC1234567890"
    prov = provider.create({"api_key": secret})

    class Resp:
        status = 401

        async def text(self):
            return f'invalid api key {secret} (sk-other-999999)'

    class Session:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        def post(self, *a, **kw):
            return _Ctx(Resp())

    class _Ctx:
        def __init__(self, resp):
            self.resp = resp

        async def __aenter__(self):
            return self.resp

        async def __aexit__(self, *exc):
            return False

    monkeypatch.setattr(provider.aiohttp, "ClientSession", Session)
    entry = prov.synthesize("你好", speaker="Chloe") if provider is mimo_tts \
        else prov.synthesize("你好")
    with pytest.raises(RuntimeError) as e:
        _run(entry)
    msg = str(e.value)
    assert secret not in msg
    assert "sk-other-999999" not in msg
    assert "***" in msg


def test_openai_pcm_mime_declares_client_default_rate():
    """`pcm` 必须把客户端缺省假设（24000/16/1）写进 MIME，不能只给 audio/pcm。"""
    mime = openai_speech.create({"api_key": "k", "response_format": "pcm"}).MIME
    assert mime == "audio/pcm;rate=24000;bits=16;ch=1"


# ---------------------------------------------------------------- 引擎发现
@pytest.mark.parametrize("name,payload", [
    ("openai_speech", {"type": "openai_speech", "api_key": "test-key"}),
    ("mimo_tts", {"type": "mimo_tts", "api_key": "test-key"}),
])
def test_engine_discovers_new_provider_by_type(name, payload):
    """插文件即注册：只写 type，引擎能从 providers/ 目录发现并装配。"""
    assert _resolve_module(name) == name
    engine = TtsEngine({"provider": name, "providers": {name: payload}})
    ring = engine.chain_status()["chain"][0]
    assert ring["type"] == name
    assert ring["active"] is True
    assert ring["streaming"] is False          # 两个都是整句协议，不假装流式
    assert ring["emotion"]["mode"] == "none"    # 未声明 EMOTION
