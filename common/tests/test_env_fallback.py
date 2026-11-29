"""回退免费档（A 档）的鲁棒性契约测试。

场景：**火山 Agent Plan 失效/过期后，主人要能退回纯免费链路**（faster-whisper + edge-direct）。
本文件把「回退能不能成功」固化成测试，避免哪天改配置规则改坏了没人知道。

已确认的现状（2026-10-31 实测，务必读完再改 env.py）：

1. `${ENV}` 插值对**所有** provider 生效，不只是现役的 —— 只要某个 provider 条目
   `enabled` 不是 false，它缺变量就会 `ConfigError` → **服务起不来**。
   即：把 `tts.provider` 改成 `edge-direct` **还不够**，链上/注册表里残留的火山条目
   仍会因为 key 缺失把启动掐死。回退时必须给火山段 `enabled: false`（见 `docs/回退手册.md`）。
2. `enabled: false` 的条目会被跳过插值、且**不入兜底链**（tts engine 过滤），因此安全。
3. ASR 与 LLM **没有兜底链**（tts 有）——火山 ASR/LLM 运行时挂了不会自动落免费档，
   只能改指针重启。这是已知缺口，登记在 `TASKS.md` 🔴 待办。
"""
import sys
import tempfile
import types
from pathlib import Path

import pytest

from common.env import ConfigError, load_config

MISSING = "ARK_TEST_FALLBACK_MISSING_KEY"

BASE = """
vad:
  provider: energy
  providers:
    energy: {type: energy}
asr:
  provider: faster-whisper
  providers:
    faster-whisper: {type: faster-whisper}
    volc-plan-asr:
      type: volc-plan-asr
{volc_asr_enabled}      api_key: ${__MISSING__}
llm:
  provider: fake
  providers:
    fake: {type: fake}
tts:
  provider: edge-direct
  providers:
    edge-direct: {type: edge_tts, voice: zh-CN-XiaoxiaoNeural}
    volc-plan-tts:
      type: volc_plan_tts
{volc_tts_enabled}      api_key: ${__MISSING__}
""".replace("__MISSING__", MISSING)


def _write(tmp: str, volc_enabled: bool) -> Path:
    flag = "" if volc_enabled else "      enabled: false\n"
    text = BASE.replace("{volc_asr_enabled}", flag).replace("{volc_tts_enabled}", flag)
    p = Path(tmp) / "c.yaml"
    p.write_text(text, encoding="utf-8")
    return p


@pytest.fixture()
def tmp():
    with tempfile.TemporaryDirectory() as d:
        yield d


def test_missing_key_on_non_active_provider_still_blocks_boot(tmp, monkeypatch):
    """**固化现状**：已切到免费档，但火山条目还挂着 enabled:true → key 缺失会掐死启动。

    这不是 bug，是 fail-closed 红线的直接后果；但它是回退时最容易踩的坑，
    所以用测试钉住行为，并在 `docs/回退手册.md` 给出正确的回退步骤。
    """
    monkeypatch.delenv(MISSING, raising=False)
    with pytest.raises(ConfigError) as e:
        load_config(_write(tmp, volc_enabled=True))
    assert MISSING in str(e.value)          # 报错要指名变量，别让人猜


def test_disabled_volc_entries_let_free_tier_boot(tmp, monkeypatch):
    """**回退正解**：火山段 `enabled: false` → 跳过插值 + 不入链 → 免费档能起来。"""
    monkeypatch.delenv(MISSING, raising=False)
    cfg = load_config(_write(tmp, volc_enabled=False))
    assert cfg["tts"]["provider"] == "edge-direct"
    assert cfg["asr"]["provider"] == "faster-whisper"


def test_free_tier_keeps_emotion_after_rollback(tmp, monkeypatch):
    """回退后情绪不能跟着没了：edge-direct 有 rate/pitch 能力，映射照常在。"""
    monkeypatch.delenv(MISSING, raising=False)
    cfg = load_config(_write(tmp, volc_enabled=False))
    cfg["tts"]["emotion"] = {
        "enabled": "auto", "base_mood": "tender",
        "maps": {"edge-direct": {"tender": {"rate": "+0%", "pitch": "+5Hz"}}},
    }
    from tts.bff import create
    eng = create(cfg["tts"])
    assert [n for n, _, _ in eng.chain] == ["edge-direct"]      # 火山没入链
    sample = eng.chain_status()["emotion"]["sample"]
    assert sample["value"] == {"rate": "+0%", "pitch": "+5Hz"}
    assert sample["dropped"] is False


def test_runtime_volc_failure_falls_back_to_edge_with_emotion(monkeypatch):
    """火山**运行时**失效（key 在但被服务端拒/超时）→ 自动落 edge，且情绪照样生效。

    这一条才是「不用火山也不坏」的运行时证据：链上降级 + 逐环重裁同时成立。
    """
    seen = {}

    class Communicate:
        def __init__(self, text, voice, **kw):
            seen.update(text=text, voice=voice, kw=kw)

        async def stream(self):
            yield {"type": "audio", "data": b"\xff\xfb\x90\x00OK"}

    mod = types.ModuleType("edge_tts")
    mod.Communicate = Communicate
    monkeypatch.setitem(sys.modules, "edge_tts", mod)

    from tts.bff import create
    cfg = {
        # 火山给了空 key：provider 会在调用时抛「缺 api_key」→ 模拟上游不可用
        "provider": "volc-plan-tts",
        "providers": {
            "volc-plan-tts": {"type": "volc_plan_tts", "api_key": ""},
            "edge-direct": {"type": "edge_tts", "voice": "zh-CN-XiaoxiaoNeural"},
        },
        "emotion": {
            "enabled": "auto", "base_mood": "playful",
            "maps": {"edge-direct": {"playful": {"rate": "+20%", "pitch": "+15Hz"}}},
        },
    }
    eng = create(cfg)
    data = _run(eng.synthesize("哈哈，今天真不错"))
    assert data is not None and data.startswith(b"\xff\xfb")   # 落到了 edge
    assert seen["kw"] == {"rate": "+20%", "pitch": "+15Hz"}     # 情绪跟着环走
    assert seen["text"] == "哈哈，今天真不错"


def _run(coro):
    import asyncio
    return asyncio.run(coro)
