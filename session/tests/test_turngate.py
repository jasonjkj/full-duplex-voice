"""入句闸 `turngate.classify`：规则表 7 行 × 2 lane，表驱动。

口径见 `docs/superpowers/specs/2026-11-14-统一打断判定与误打断续播-design.md` §三。
判定顺序固定：空 → 回声 → 关键词 → 附和 → （仅 idle）问句后附和 → 时长闸 →
字数闸 → 默认 REAL；时长 / 字数两道闸只在 `lane="barge"` 生效。
"""
import pytest

from session.core.turngate import (
    GateContext,
    Verdict,
    classify,
    echo_norm,
    is_backchannel,
    real_chars,
)

KW = ("打断", "停下")


def ctx(**kw) -> GateContext:
    base = dict(keywords=KW, ai_recent=(), min_voice_ms=500, min_text_chars=2,
                ai_asked_question=False)
    base.update(kw)
    return GateContext(**base)


def judge(norm, *, lane, voice_ms=0, **kw):
    return classify(norm, lane=lane, voice_ms=voice_ms, ctx=ctx(**kw))


# --------------------------------------------------------------- 规则 1：空


@pytest.mark.parametrize("lane", ["barge", "idle"])
@pytest.mark.parametrize("text", ["", "   ", "…", "！？"])
def test_empty_is_noise(lane, text):
    assert judge(text, lane=lane) == (Verdict.NOISE, "empty")


# --------------------------------------------------------------- 规则 2：回声


@pytest.mark.parametrize("lane", ["barge", "idle"])
def test_echo_of_recent_ai_sentence(lane):
    """≥4 字且是最近 AI 句子子串 → 回声，两条 lane 都拦。"""
    assert judge("你可以随时打断我", lane=lane,
                 ai_recent=("好的，你可以随时打断我。",)) == (Verdict.ECHO, "echo")


def test_echo_normalizes_emoji_and_punctuation():
    """基准是展示文本（含 emoji），转写无 emoji：两侧归一化后才能比出子串。"""
    norm = echo_norm("你可以打断我")
    assert norm == "你可以打断我"
    assert judge("你可以打断我", lane="barge",
                 ai_recent=("你可以😊打断我。",)) == (Verdict.ECHO, "echo")


def test_short_word_is_not_echo():
    """<4 字的转写一律不算回声：否则「打断」会被 AI 文本里的同字吞掉。"""
    assert judge("打断", lane="barge",
                 ai_recent=("你可以随时打断我。",)) == (Verdict.REAL, "keyword:打断")


# --------------------------------------------------------------- 规则 3：关键词


@pytest.mark.parametrize("lane", ["barge", "idle"])
def test_keyword_wins_even_without_voice_duration(lane):
    """关键词是最确定的路径：不等 500ms、不看字数、两条 lane 都生效。"""
    assert judge("打断，别说了", lane=lane, voice_ms=0) == (
        Verdict.REAL, "keyword:打断")


def test_keyword_still_blocked_by_echo_gate():
    """回声闸在关键词之前：AI 刚说的整句被复述 → 不算打断。"""
    assert judge("你可以随时打断我", lane="barge", voice_ms=900,
                 ai_recent=("你可以随时打断我。",)) == (Verdict.ECHO, "echo")


# --------------------------------------------------------------- 规则 4/5：附和


@pytest.mark.parametrize("text", ["嗯", "对", "好的", "嗯对", "对对", "好的好的。"])
def test_backchannel_is_not_barge(text):
    assert judge(text, lane="barge", voice_ms=900)[0] is Verdict.BACKCHANNEL


def test_backchannel_is_not_idle_turn_without_question():
    assert judge("嗯", lane="idle") == (Verdict.BACKCHANNEL, "backchannel")


def test_backchannel_answers_ai_question_in_idle_lane():
    """AI 上句是问句：空闲期的「嗯」= 回答，必须放行。"""
    assert judge("嗯", lane="idle", ai_asked_question=True) == (
        Verdict.REAL, "answer")


def test_question_answer_does_not_apply_to_barge_lane():
    """出声期就算 AI 上句是问句，「嗯」也只是附和，不当插话。"""
    assert judge("嗯", lane="barge", voice_ms=900,
                 ai_asked_question=True)[0] is Verdict.BACKCHANNEL


# --------------------------------------------------------------- 规则 6/7：双闸


def test_short_voice_does_not_barge():
    assert judge("这个回答太长", lane="barge", voice_ms=300) == (
        Verdict.NOISE, "short")


def test_voice_at_threshold_passes():
    assert judge("这个回答太长", lane="barge", voice_ms=500) == (
        Verdict.REAL, "voice:500ms/6字")


def test_single_real_char_does_not_barge():
    # 「嗯咳」：语气词 + 1 个实义字，既不是纯附和也过不了字数闸
    assert judge("嗯咳", lane="barge", voice_ms=900) == (
        Verdict.NOISE, "few_chars")


def test_duration_and_chars_gates_are_barge_only():
    """空闲 lane 不启用 6/7：短指令「走」「停」不能被吞。"""
    assert judge("走", lane="idle") == (Verdict.REAL, "text")
    assert judge("停", lane="idle") == (Verdict.REAL, "text")


# --------------------------------------------------------------- 默认


def test_default_real_reports_voice_detail():
    assert judge("这个回答太长了", lane="barge", voice_ms=900) == (
        Verdict.REAL, "voice:900ms/7字")


def test_idle_default_detail_is_text():
    assert judge("帮我查一下天气", lane="idle") == (Verdict.REAL, "text")


# --------------------------------------------------------------- 纯函数面


def test_real_chars_counts_content_only():
    assert real_chars("嗯…那个") == 2
    assert real_chars("嗯") == 0
    assert real_chars("好") == 1


def test_is_backchannel_requires_short_utterance():
    assert is_backchannel("嗯嗯嗯嗯")
    assert is_backchannel("好的好的")
    assert not is_backchannel("嗯我知道了")
    assert not is_backchannel("好的，帮我查一下。")
