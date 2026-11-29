"""语气插槽集成测试（2026-10-31 落地 S0+S1+S2）。

主人红线：**不用火山 TTS 也不能坏，换 lane 要兼容**。
本文件的核心不是「情绪好不好听」，而是以下几条兼容性契约：

1. 同一个 mood 在不同 lane 拿到**各自的**映射值（每 lane 一份，不是全局一份）
2. 落到不认标签的 lane → 标签**必须剥掉**（edge 会把 [开心] 当字念）
3. 兜底落环时**按新环重裁一次**（这是「换 lane 不坏」的焊点）
4. 没能力的 provider → 丢弃平念，**不抛、不断轮**
5. 不写 `emotion:` 段 → 与改造前行为**完全一致**
"""
import asyncio
import json
import sys
import tempfile
import types
from pathlib import Path

import pytest

from tts.bff import create

pytestmark = pytest.mark.asyncio

BASE = {"enabled": "auto", "base_mood": "tender",
        "sources": {"explicit_tag": False, "context": True, "base": True}}


def _cfg(chain, active, emotion=None, **kw):
    c = {"provider": active, "providers": chain}
    if emotion is not None:
        c["emotion"] = emotion
    c.update(kw)
    return create(c)


def _prov(eng, name):
    return dict((n, p) for n, p, _ in eng.chain)[name]


# ---------------------------------------------------------------- 1. 每 lane 一份映射

async def test_same_mood_maps_per_lane():
    """同一个 mood=tender：a 环拿到自己的标量值，b 环拿到自己的 dict 值。"""
    eng = _cfg({
        "a": {"type": "fake", "emotion_mode": "param", "emotion_values": ["温柔"], "fail": True},
        "b": {"type": "fake", "emotion_mode": "param", "emotion_params": ["rate", "pitch"]},
    }, "a", dict(BASE, maps={
        "a": {"tender": "温柔"},
        "b": {"tender": {"rate": "+0%", "pitch": "+5Hz"}},
    }))
    assert await eng.synthesize("你好") is not None
    assert _prov(eng, "a").emotions == ["温柔"]          # a 环失败，但它的映射值确实是「温柔」
    assert _prov(eng, "b").emotions == [{"rate": "+0%", "pitch": "+5Hz"}]


async def test_params_whitelist_filters_before_send():
    """映射表里混进白名单外的键（speaker）→ 投递前就丢掉，下游收不到脏键。"""
    eng = _cfg({"a": {"type": "fake", "emotion_mode": "param", "emotion_params": ["rate"]}},
               "a", dict(BASE, maps={"a": {"tender": {"rate": "+5%", "speaker": "boom"}}}))
    await eng.synthesize("你好")
    assert _prov(eng, "a").emotions == [{"rate": "+5%"}]


# ------------------------------------------------- 按连接覆盖的基调（hello.overrides.mood）

def _rule_engine():
    """P2 规则表：含「哈哈」→ playful；base_mood=tender。"""
    return _cfg({"a": {"type": "fake", "emotion_mode": "param",
                       "emotion_values": ["温柔", "俏皮", "生气"]}},
                "a", dict(BASE, rules=[{"match": "哈哈", "mood": "playful"}],
                          maps={"a": {"tender": "温柔", "playful": "俏皮", "fierce": "生气"}}))


async def test_base_mood_override_replaces_only_the_base_layer():
    """覆盖基调**只顶 P4**：P2 规则照常优先，否则规则表白配。"""
    eng = _rule_engine()
    await eng.synthesize_ex("哈哈哈", base_mood="fierce")
    assert _prov(eng, "a").emotions == ["俏皮"]      # P2 命中，覆盖没抢


async def test_base_mood_override_applies_when_no_rule_hits():
    eng = _rule_engine()
    await eng.synthesize_ex("今天天气不错", base_mood="fierce")
    assert _prov(eng, "a").emotions == ["生气"]      # 兜底层被顶掉


async def test_base_mood_none_keeps_config_behaviour():
    """不覆盖（None）= 与改造前逐字节一致（缺省行为零变化的硬约束）。"""
    eng = _rule_engine()
    await eng.synthesize_ex("今天天气不错")
    assert _prov(eng, "a").emotions == ["温柔"]      # 走 config 的 base_mood=tender


# ---------------------------------------------------------------- 2/3. 标签与落环重裁

async def test_tag_is_stripped_on_non_inline_lane():
    """P1 标签认领出 mood 后，投喂给不认标签的 lane 前必须把标签剥掉。"""
    eng = _cfg({"a": {"type": "fake", "emotion_mode": "param", "emotion_params": ["rate"]}},
               "a", dict(BASE, sources={"explicit_tag": True, "context": True, "base": True},
                         aliases={"开心": "playful"},
                         maps={"a": {"playful": {"rate": "+20%"}}}))
    await eng.synthesize("[开心]今天天气不错")
    assert _prov(eng, "a").texts == ["今天天气不错"]      # 标签被剥
    assert _prov(eng, "a").emotions == [{"rate": "+20%"}]  # mood 来自标签


async def test_inline_lane_keeps_tag_and_fallback_ring_re_strips():
    """**核心**：active 是 inline 环（保留标签）→ 失败落 param 环 → 按新环重裁，标签必剥。

    这一条焊死「换 lane 不坏」：同一句文本，落到哪环就按哪环的能力办，
    绝不会出现「火山配的标签被 edge 念出来」。
    """
    eng = _cfg({
        "inline-a": {"type": "fake", "emotion_mode": "inline", "fail": True},
        "param-b": {"type": "fake", "emotion_mode": "param", "emotion_params": ["rate"]},
    }, "inline-a", dict(BASE, sources={"explicit_tag": True, "context": True, "base": True},
                        aliases={"开心": "playful"},
                        maps={"inline-a": {"playful": "[开心]"},
                              "param-b": {"playful": {"rate": "+10%"}}}))
    assert await eng.synthesize("[开心]今天天气不错") is not None
    a, b = _prov(eng, "inline-a"), _prov(eng, "param-b")
    assert a.texts == ["[开心]今天天气不错"]   # inline 环：标签留着让模型读
    assert a.emotions == ["[开心]"]
    assert b.texts == ["今天天气不错"]         # 落 param 环：重裁后剥干净
    assert b.emotions == [{"rate": "+10%"}]


# ---------------------------------------------------------------- 4. 没能力 / 不配 = 平念

async def test_provider_without_capability_drops_mood_silently():
    """没声明 EMOTION 的 provider：mood 被丢弃，平念，不抛、不断轮。"""
    eng = _cfg({"a": {"type": "fake"}}, "a", dict(BASE, maps={"a": {"tender": "温柔"}}))
    data = await eng.synthesize("你好")
    assert data is not None                       # 照常出声
    assert _prov(eng, "a").emotions == [None]     # 没能力 → 不传
    r = eng._resolve_emotion("a", _prov(eng, "a"), "tender")
    assert r.dropped is True and "平念" in r.reason


async def test_emotion_fail_provider_does_not_break_turn():
    """能力声明「撒谎」（声称 param 但收到就抛）→ 按既有纪律落下一环，不外抛。"""
    eng = _cfg({
        "liar": {"type": "fake", "emotion_mode": "param", "emotion_fail": True},
        "ok": {"type": "fake"},
    }, "liar", dict(BASE, maps={"liar": {"tender": "温柔"}}))
    assert await eng.synthesize("你好") is not None


async def test_no_emotion_config_equals_pre_change_behaviour():
    """**兼容底线**：不写 emotion 段 = 与改造前完全一致（不传 emotion、不剥任何东西）。"""
    eng = _cfg({"a": {"type": "fake", "emotion_mode": "param"}}, "a", None)
    await eng.synthesize("你好[注1]")
    assert _prov(eng, "a").emotions == [None]
    assert _prov(eng, "a").texts == ["你好[注1]"]     # 正文方括号不该被动
    assert eng.chain_status()["emotion"]["enabled"] is False


async def test_enabled_off_is_a_one_line_kill_switch():
    eng = _cfg({"a": {"type": "fake", "emotion_mode": "param", "emotion_params": ["rate"]}},
               "a", dict(BASE, enabled="off", maps={"a": {"tender": {"rate": "+5%"}}}))
    await eng.synthesize("你好")
    assert _prov(eng, "a").emotions == [None]


# ---------------------------------------------------------------- 5. 现役真 provider 的能力事实

async def test_volc_and_edge_both_declare_param_but_speak_different_schemas():
    """现役两档**都有**语气能力，术语形态却完全不同：

    - 火山：标量，值是**自然语言语音指令**（落到 additions.context_texts）
    - edge：dict，值是 rate/pitch（受 params 白名单过滤）

    这条锁住两件事：
    1. 火山 lane 不再平念（2026-11-01 真机校对 context_texts 生效后，从 none 升为 param）；
    2. 两种形态不会互相污染 —— 谁都不许把对方的值 schema 强加过来。
    """
    eng = _cfg({
        "volc-plan-tts": {"type": "volc_plan_tts", "api_key": "k"},
        "edge-direct": {"type": "edge_tts"},
    }, "volc-plan-tts", dict(BASE, maps={
        "volc-plan-tts": {"tender": "用温柔宠溺的语气说话"},
        "edge-direct": {"tender": {"rate": "+0%", "pitch": "+5Hz"}},
    }))
    st = eng.chain_status()
    modes = {r["name"]: r["emotion"]["mode"] for r in st["chain"]}
    assert modes == {"volc-plan-tts": "param", "edge-direct": "param"}
    assert st["emotion"]["sample"]["dropped"] is False       # 火山已具备能力 → 不再平念
    assert st["emotion"]["sample"]["value"] == "用温柔宠溺的语气说话"
    assert "key" not in str(st).lower()                      # health 不含任何 key


async def test_volc_injects_context_texts_only_when_emotion_given():
    """context_texts 只在带了 emotion 时才出现。

    前半句是「情绪要到达请求体」的正向证据；
    **后半句更重要** —— 没给 emotion 时请求体必须和改造前逐字节一致，
    这是「新增能力维度不许改变缺省行为」的焊点（框架承诺第 8 条）。
    """
    from tts.providers.volc_plan_tts import VolcPlanTtsProvider

    prov = VolcPlanTtsProvider({"api_key": "k"})
    plain = json.loads(prov._payload("你好")["req_params"]["additions"])
    assert plain == {"disable_markdown_filter": True}        # 与改造前一致
    assert "context_texts" not in plain

    with_mood = json.loads(
        prov._payload("你好", "用温柔宠溺的语气说话")["req_params"]["additions"])
    assert with_mood["context_texts"] == ["用温柔宠溺的语气说话"]
    assert with_mood["disable_markdown_filter"] is True      # 原有 additions 不被覆盖掉


async def test_active_capability_is_never_borrowed_from_fallback_ring():
    """与流式同款红线：能力只认**正在用的这一环**，绝不从兜底链借。"""
    eng = _cfg({
        "edge-direct": {"type": "edge_tts"},
        "volc-plan-tts": {"type": "volc_plan_tts", "api_key": "k"},
    }, "edge-direct", dict(BASE, maps={"edge-direct": {"tender": {"rate": "+0%", "pitch": "+5Hz"}}}))
    r = eng._resolve_emotion("edge-direct", _prov(eng, "edge-direct"), "tender")
    assert r.value == {"rate": "+0%", "pitch": "+5Hz"}       # 用的是 edge 自己的能力
    assert r.dropped is False


async def test_edge_direct_receives_rate_pitch(monkeypatch):
    """S2 真落地：edge_tts.Communicate 收到映射后的 rate/pitch（不配情绪时不传）。"""
    seen = {}

    class Communicate:
        def __init__(self, text, voice, **kw):
            seen.update(text=text, voice=voice, kw=kw)

        async def stream(self):
            yield {"type": "audio", "data": b"\xff\xfb\x90\x00OK"}

    mod = types.ModuleType("edge_tts")
    mod.Communicate = Communicate
    monkeypatch.setitem(sys.modules, "edge_tts", mod)

    emo = dict(BASE, sources={"explicit_tag": True, "context": False, "base": True},
               maps={"edge-direct": {"playful": {"rate": "+20%", "pitch": "+15Hz"}}})
    eng = _cfg({"edge-direct": {"type": "edge_tts", "voice": "zh-CN-XiaoxiaoNeural"}},
               "edge-direct", emo)
    assert await eng.synthesize("[playful]哈哈，真好") is not None
    assert seen["kw"] == {"rate": "+20%", "pitch": "+15Hz"}
    assert seen["text"] == "哈哈，真好"                       # 标签剥掉

    seen.clear()
    eng2 = _cfg({"edge-direct": {"type": "edge_tts"}}, "edge-direct", None)
    await eng2.synthesize("哈哈，真好")
    assert seen["kw"] == {}                                   # 反面：不配就不传


# ---------------------------------------------------------------- 决策链（P1→P2→P4）

async def test_chain_priority_tag_beats_rule_beats_base():
    maps = {"a": {"playful": {"rate": "+20%"}, "tender": {"rate": "+0%"}}}
    emo = dict(BASE, sources={"explicit_tag": True, "context": True, "base": True},
               aliases={"开心": "playful"}, maps=maps)
    eng = _cfg({"a": {"type": "fake", "emotion_mode": "param", "emotion_params": ["rate"]}},
               "a", emo)
    await eng.synthesize("[开心]哈哈")           # 标签与规则同时命中 → 标签优先（不混合）
    assert _prov(eng, "a").emotions[-1] == {"rate": "+20%"}
    await eng.synthesize("你吃饭了吗？")          # 无标签 → P2 规则（问句→tender）
    assert _prov(eng, "a").emotions[-1] == {"rate": "+0%"}
    await eng.synthesize("好的。")                # 都无 → P4 基调
    assert _prov(eng, "a").emotions[-1] == {"rate": "+0%"}


async def test_context_layer_can_be_switched_off():
    """规则层关掉 → 全链落到基调（每层可关，关掉即下落一层）。"""
    emo = dict(BASE, sources={"explicit_tag": False, "context": False, "base": True},
               maps={"a": {"playful": {"rate": "+20%"}, "tender": {"rate": "+0%"}}})
    eng = _cfg({"a": {"type": "fake", "emotion_mode": "param", "emotion_params": ["rate"]}},
               "a", emo)
    await eng.synthesize("哈哈哈，太好笑了")       # 规则本会命中 playful，但层已关
    assert _prov(eng, "a").emotions[-1] == {"rate": "+0%"}


# ---------------------------------------------------------------- S0：流式兜底路径补测

async def test_stream_success_yields_pieces_and_synthesizes_once():
    eng = _cfg({"a": {"type": "fake", "streaming": True, "stream_pieces": 3}}, "a", None)
    pieces = [c async for c in eng.stream_sentence("你好，主人。")]
    assert len(pieces) == 3 and _prov(eng, "a").calls == 1     # 恰好一次合成


async def test_stream_failure_falls_back_to_whole_once():
    """流式抛错 → 回落整句，**只产出一段**、不外抛（设计稿 §7.2 的测试盲区）。"""
    eng = _cfg({"a": {"type": "fake", "streaming": True, "stream_fail": True}}, "a", None)
    pieces = [c async for c in eng.stream_sentence("你好，主人。")]
    assert len(pieces) == 1 and pieces[0].startswith(b"\xff\xfb")


async def test_stream_without_capability_equals_one_whole_piece():
    eng = _cfg({"a": {"type": "fake"}}, "a", None)
    assert len([c async for c in eng.stream_sentence("你好")]) == 1


async def test_fallback_ring_gets_original_text_not_active_cleaned():
    """降级方向**只减不增**：前一环按自己规则洗过的文本，不得喂给后一环。

    场景：active 是 param 环（投喂前剥掉 `[开心]`），流式失败、整句也失败 →
    落到 inline 备环（它靠标签识别情绪）。旧实现先在 active 环规则下把文本洗一次，
    再把**洗过的文本**交给整句链，备环拿到的正文里已经没有标签；
    新实现把**原始文本**还给整句链，每环按自己的规则重洗，备环因此还能看到 `[开心]`。
    """
    eng = _cfg({
        "param-a": {"type": "fake", "emotion_mode": "param", "emotion_params": ["rate"],
                    "streaming": True, "stream_fail": True, "fail": True},
        "inline-b": {"type": "fake", "emotion_mode": "inline"},
    }, "param-a", dict(BASE, sources={"explicit_tag": True, "context": True, "base": True},
                       aliases={"开心": "playful"},
                       maps={"param-a": {"playful": {"rate": "+10%"}},
                             "inline-b": {"playful": "[开心]"}}))
    pieces = [p async for p in eng.stream_sentence("[开心]今天天气不错")]
    assert len(pieces) == 1 and pieces[0].startswith(b"\xff\xfb")
    a, b = _prov(eng, "param-a"), _prov(eng, "inline-b")
    assert a.texts == ["今天天气不错"]            # active 按自己的规则剥干净
    assert b.texts == ["[开心]今天天气不错"]       # 备环拿到原始文本：标签还在，能认


# ---------------------------------------------------------------- voice-alt：静态→动态
