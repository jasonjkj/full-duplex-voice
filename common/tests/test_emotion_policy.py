"""common/emotion_policy.py 单测：能力 / 策略 / 裁决三件事拆开后各自的边界。

与 test_stream_policy.py 同构 —— 那边测「流式」维度，这边测「语气」维度。
"""
import pytest

from common.emotion_policy import (
    EmotionMode, detect_emotion_capability, describe_emotion_capability, resolve_emotion,
)


# ---------------------------------------------------------------- 能力探测

class _P:
    def __init__(self, emotion="__absent__", capable=None, type="p"):
        if emotion != "__absent__":
            self.EMOTION = emotion
        self.type = type
        if capable is not None:
            self.emotion_capable = capable


def test_undeclared_is_unknown_and_treated_as_none():
    cap = detect_emotion_capability(_P())
    assert cap.mode is EmotionMode.UNKNOWN
    assert cap.supports_emotion is False      # 未声明 = 不支持（安全侧）


def test_explicit_none_mode():
    cap = detect_emotion_capability(_P("none"))
    assert cap.mode is EmotionMode.NONE and cap.supports_emotion is False


def test_param_mode_with_whitelists():
    cap = detect_emotion_capability(_P({"mode": "param", "values": ["温柔"], "params": ["rate"]}))
    assert cap.mode is EmotionMode.PARAM
    assert cap.values == ("温柔",) and cap.params == ("rate",)


def test_inline_mode():
    assert detect_emotion_capability(_P("inline")).mode is EmotionMode.INLINE


def test_declared_none_asks_method():
    """EMOTION = None 与「没声明」同义 → 转问 emotion_capable()（与流式维度一致）。"""
    cap = detect_emotion_capability(_P(None, capable=lambda: "param"))
    assert cap.mode is EmotionMode.PARAM and cap.declared_by == "emotion_capable()"


def test_method_raises_degrades_to_none():
    def boom():
        raise RuntimeError("x")
    assert detect_emotion_capability(_P(None, capable=boom)).mode is EmotionMode.NONE


def test_unknown_mode_string_is_none():
    assert detect_emotion_capability(_P("banana")).mode is EmotionMode.NONE


def test_describe_contains_no_key():
    d = describe_emotion_capability(_P("param"))
    assert d["mode"] == "param" and d["supports"] is True
    assert "key" not in str(d).lower()


# ---------------------------------------------------------------- 裁决：无输入 / 关策略

def test_no_mood_and_no_emotion_line_leaves_text_untouched():
    """**兼容底线**：整条情绪线没配置 → 裁决层不该产生任何新行为，连文本都不碰。"""
    r = resolve_emotion({}, _P("param"), None)
    assert r.value is None and r.strip_tags is False and r.dropped is False
    assert "原样" in r.reason


def test_no_mood_but_emotion_line_configured_still_strips():
    """配了情绪线、本句没情绪 → 仍剥：那时方括号只可能是 LLM 吐的标签，念出来是事故。"""
    r = resolve_emotion({}, _P("param"), None, emotion_cfg={"base_mood": None})
    assert r.value is None and r.strip_tags is True


def test_policy_off_forces_plain_even_with_capability():
    r = resolve_emotion({"emotion": "off"}, _P("param"), "tender",
                        emotion_cfg={"maps": {"a": {"tender": "gentle"}}}, lane="a")
    assert r.value is None and r.dropped is False


# ---------------------------------------------------------------- 裁决：有能力

CFG = {"maps": {
    "a": {"tender": "gentle", "playful": {"rate": "+20%", "pitch": "+15Hz", "speaker": "x"}},
    "by-type": {"deep": "low"},
}}


def test_param_maps_scalar():
    r = resolve_emotion({}, _P("param"), "tender", lane="a", emotion_cfg=CFG)
    assert r.value == "gentle" and r.dropped is False and r.strip_tags is True


def test_param_maps_dict_and_param_whitelist_filters_unknown_keys():
    """params 白名单外的键（speaker）不得透传 —— 防脏键塞进下游请求体。"""
    r = resolve_emotion({}, _P({"mode": "param", "params": ["rate", "pitch"]}),
                        "playful", lane="a", emotion_cfg=CFG)
    assert r.value == {"rate": "+20%", "pitch": "+15Hz"}


def test_unmapped_mood_is_dropped_never_passthrough():
    """**核心红线**：mood 在本 lane 没有映射 → 丢弃平念，绝不把中立名直传给 provider。"""
    r = resolve_emotion({}, _P("param"), "fierce", lane="a", emotion_cfg=CFG)
    assert r.value is None and r.dropped is True
    assert "fierce" in r.reason and "平念" in r.reason


def test_map_lookup_falls_back_to_provider_type():
    r = resolve_emotion({}, _P("param", type="by-type"), "deep", lane="whatever",
                        emotion_cfg=CFG)
    assert r.value == "low"


def test_param_whitelist_rejects_scalar_value():
    """声明「我收 rate/pitch」却映射成标量 → 丢弃并说清原因。

    否则 provider 内部会静默忽略（平念），排查时以为生效了 —— 配置错误必须看得见。
    """
    r = resolve_emotion({}, _P({"mode": "param", "params": ["rate", "pitch"]}),
                        "tender", lane="a", emotion_cfg=CFG)
    assert r.value is None and r.dropped is True and "dict" in r.reason


def test_values_whitelist_rejects_unknown_value():
    r = resolve_emotion({}, _P({"mode": "param", "values": ["温柔"]}), "tender",
                        lane="a", emotion_cfg=CFG)
    assert r.value is None and r.dropped is True      # gentle 不在白名单


def test_inline_keeps_tags_in_text():
    r = resolve_emotion({}, _P("inline"), "playful", lane="a", emotion_cfg=CFG)
    assert r.strip_tags is False                      # 只有 inline 才保留标签
    assert r.value == {"rate": "+20%", "pitch": "+15Hz", "speaker": "x"}


# ---------------------------------------------------------------- 裁决：没能力 / 不符

def test_no_capability_drops_silently_under_auto():
    r = resolve_emotion({}, _P("none"), "tender", lane="a", emotion_cfg=CFG)
    assert r.value is None and r.dropped is True and r.mismatch is False
    assert r.strip_tags is True


def test_policy_on_without_capability_is_mismatch():
    """要语气但 provider 没能力：不崩（保可用性），但一定看得见。"""
    r = resolve_emotion({}, _P("none"), "tender", lane="a", emotion_cfg={"enabled": "on"})
    assert r.mismatch is True and r.dropped is True


def test_entry_emotion_overrides_global_policy():
    """per-lane 可以单独关（换 lane 不坏的另一半：单环可切）。"""
    r = resolve_emotion({"emotion": "off"}, _P("param"), "tender", lane="a",
                        emotion_cfg={"enabled": "on", "maps": CFG["maps"]})
    assert r.value is None and r.dropped is False


def test_legacy_true_false_policy_words():
    assert resolve_emotion({"emotion": False}, _P("param"), "tender",
                           lane="a", emotion_cfg=CFG).value is None


@pytest.mark.parametrize("mood", ["tender", "playful", "fierce"])
def test_resolution_is_serializable(mood):
    d = resolve_emotion({}, _P("param"), mood, lane="a", emotion_cfg=CFG).as_dict()
    assert set(d) == {"value", "mode", "strip_tags", "dropped", "mismatch", "reason"}
