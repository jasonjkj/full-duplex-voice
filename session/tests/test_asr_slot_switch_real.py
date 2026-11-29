"""「听」槽切换的**真实链路**测试：不 monkeypatch `asr_for`、不 monkeypatch `_apply_engines`。

链路：`wiring.build_services`（真实装配）→ `Session.on_ctl(hello)` → `sanitize`
→ `_apply_engines` → 真实 `asr_for` → `AsrEngine`（走 `asr/providers/` 目录注册表）
→ `transcribe` 结果。

引擎用两个探针 provider（`probe_alpha` / `probe_beta`）替代真实模型：本机没有
sensevoice 模型文件、volc 又要网络凭据，跑不出可辨识结果。探针经产品既有入口
注册（插 `asr/providers/*.py` 即注册），不是测试里的假分支；生产配置不登记它们。
"""
from __future__ import annotations

import json

from gateway.core.wiring import build_services
from session.core.session import Session

DEFAULT_ASR = "probe-alpha"
OTHER_ASR = "probe-beta"

# 1s / 16k mono s16le（与 session/bff.py selftest 同源，整句直接进 turn，不经过 VAD）
PCM = b"\x01\x00" * 16000


class FakeWS:
    """收下行帧的最小 WS：JSON 解析成 dict，二进制只记长度。"""

    closed = False

    def __init__(self):
        self.sent: list[dict] = []

    async def send_str(self, s: str):
        self.sent.append(json.loads(s))

    async def send_bytes(self, b: bytes):
        self.sent.append({"type": "@bin", "len": len(b)})

    def transcripts(self) -> list[str]:
        return [e["text"] for e in self.sent if e.get("type") == "input.transcript"]


def make_cfg(tmp_path) -> dict:
    """最小可装配配置：llm/tts 用 fake（不联网），asr 只登记两个探针。"""
    return {
        "service": {"name": "asr-slot-test", "home": str(tmp_path)},
        "gateway": {"protocol_version": 1},
        "audio": {"in": {"frame_ms": 20}},
        "vad": {"provider": "energy", "providers": {"energy": {}}},
        "asr": {"provider": DEFAULT_ASR,
                "providers": {DEFAULT_ASR: {}, OTHER_ASR: {}}},
        "llm": {"provider": "fake", "history_turns": 20,
                "persona": {"inject": "client", "system_prompt": "p"},
                "providers": {"fake": {"reply": "收到。"}}},
        "tts": {"provider": "fake", "concurrency": 1, "lookahead": 1,
                "sentence": {"delimiters": "。！？!?", "min_chars": 3,
                             "hard_wrap_chars": 26, "comma": "，,"},
                "providers": {"fake": {"type": "fake"}}},
    }


async def make_session(tmp_path):
    svc = build_services(make_cfg(tmp_path))
    await svc.asr.warmup()
    ws = FakeWS()
    return Session(ws, svc), ws


async def hello(sess, overrides: dict | None = None) -> dict:
    msg = {"type": "session.hello", "client": "android", "protocol": 1}
    if overrides is not None:
        msg["overrides"] = overrides
    await sess.on_ctl(msg)
    return sess.ws.sent[-1]          # ready


async def one_turn(sess) -> str:
    before = len(sess.ws.transcripts())
    await sess.start_turn(PCM)
    await sess.turn
    texts = sess.ws.transcripts()
    assert len(texts) == before + 1, texts
    return texts[-1]


async def test_switch_asr_slot_result_comes_from_new_engine(tmp_path):
    """指定 probe-beta 后，转写结果必须带 BETA 标签（不是只有实例不同）。"""
    sess, ws = await make_session(tmp_path)
    ready = await hello(sess, {"asr": OTHER_ASR})

    assert ready["asr"]["provider"] == OTHER_ASR
    assert ready["overrides"]["active"]["asr"] == OTHER_ASR
    assert sess.asr.provider_name == OTHER_ASR
    assert (await one_turn(sess)).startswith("PROBE-BETA#")


async def test_switch_back_result_comes_from_original_engine(tmp_path):
    """先切到 beta，再切回默认 alpha：结果随之回到 ALPHA 标签。"""
    sess, ws = await make_session(tmp_path)

    await hello(sess, {"asr": OTHER_ASR})
    assert (await one_turn(sess)).startswith("PROBE-BETA#")

    ready = await hello(sess, {"asr": DEFAULT_ASR})
    assert ready["asr"]["provider"] == DEFAULT_ASR
    assert sess.asr.provider_name == DEFAULT_ASR
    assert (await one_turn(sess)).startswith("PROBE-ALPHA#")


async def test_unknown_asr_slot_value_dropped_default_engine(tmp_path):
    """菜单外的值被 sanitize 丢弃：active 为空、仍用默认引擎，结果带 ALPHA 标签。"""
    sess, ws = await make_session(tmp_path)
    ready = await hello(sess, {"asr": "no-such-provider"})

    assert ready["overrides"]["active"] == {}
    assert ready["asr"]["provider"] == DEFAULT_ASR
    assert sess.asr.provider_name == DEFAULT_ASR
    assert (await one_turn(sess)).startswith("PROBE-ALPHA#")
