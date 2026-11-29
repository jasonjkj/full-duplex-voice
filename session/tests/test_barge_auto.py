"""自动档双闸的调用面：`关键词 或（持续有声 ≥500ms 且 实义字 ≥2）`。

规则本体已收口到 `session/core/turngate.py`（2026-11-14），本文件只验
「BargeJudge 把状态与参数正确装进 GateContext」这一层；规则表本身的覆盖在
`test_turngate.py`。
"""
from session.core.barge import BargeJudge
from session.core.turngate import Verdict, is_backchannel, real_chars


def mk(**kw) -> BargeJudge:
    return BargeJudge(keywords=["打断"], min_audio_s=0.3, **kw)


def verdict(norm, *, voice_ms=0, **kw):
    return mk(**kw).classify(norm, lane="barge", voice_ms=voice_ms)


# --------------------------------------------------------------- 关键词快路径


def test_keyword_hits_without_waiting_for_voice_duration():
    """关键词是最确定的路径：不等 500ms，命中即断。"""
    assert verdict("打断", voice_ms=0) == (Verdict.REAL, "keyword:打断")


def test_keyword_still_blocked_by_echo_gate():
    """回声闸在关键词之前：AI 刚说的整句被复述 → 不算打断。"""
    j = mk()
    j.note_ai_sentence("你可以随时打断我")
    assert j.classify("你可以随时打断我", lane="barge", voice_ms=900) == (
        Verdict.ECHO, "echo")


# --------------------------------------------------------------- 第一道闸：时长


def test_short_voice_does_not_barge_even_with_real_text():
    """有声不足 500ms（一声咳嗽的量级）→ 不断，哪怕转写出了实义字。"""
    assert verdict("这个回答太长", voice_ms=300) == (Verdict.NOISE, "short")


def test_voice_at_threshold_barges():
    """正好到 500ms 且实义字够 → 断（边界含等号）。"""
    assert verdict("这个回答太长", voice_ms=500) == (Verdict.REAL, "voice:500ms/6字")


# --------------------------------------------------------------- 第二道闸：内容


def test_filler_only_does_not_barge():
    """只响不算，只算也不够：全是语气词 → 实义字 0，不断。"""
    assert verdict("嗯……啊", voice_ms=900)[0] is Verdict.BACKCHANNEL


def test_backchannel_does_not_barge():
    """附和声白名单：嗯/对/好的/嗯对 → 你在听，不是你要说话。"""
    for text in ("嗯", "对", "好的", "嗯对", "对对"):
        assert verdict(text, voice_ms=900)[0] is not Verdict.REAL, text


def test_single_real_char_is_not_enough():
    """实义字只有 1 个 → 不到 min_text_chars，不断。"""
    assert verdict("嗯咳", voice_ms=900) == (Verdict.NOISE, "few_chars")


def test_two_real_chars_barge():
    """两个实义字就够（阈值取 2：再高会漏掉「不是」「等等」这类真实插话）。"""
    assert verdict("不是", voice_ms=900) == (Verdict.REAL, "voice:900ms/2字")


# --------------------------------------------------------------- 结构化判据


def test_real_chars_counts_content_only():
    """实义字数：扣掉语气词与标点。「嗯…那个」→ 2（那、个）；「好」算 1 个（表态字，
    但整句只有它时会被附和声白名单拦掉，见上一条）。"""
    assert real_chars("嗯…那个") == 2
    assert real_chars("嗯") == 0
    assert real_chars("好") == 1


def test_is_backchannel_requires_short_utterance():
    """整句由附和单元（可重复）构成才算附和：「嗯嗯嗯嗯」「好的好的」是，「嗯我知道了」不是。"""
    assert is_backchannel("嗯嗯")
    assert is_backchannel("嗯嗯嗯嗯")
    assert is_backchannel("好的好的")
    assert not is_backchannel("嗯我知道了")
    assert not is_backchannel("好的好的我知道了")


def test_is_backchannel_ignores_punctuation():
    """生产 ASR 带标点（「好的好的。」）：不剥标点会漏判成实义句 → 既挂起又打断。"""
    assert is_backchannel("好的。")
    assert is_backchannel("好的好的。")
    assert is_backchannel("嗯，对。")
    assert is_backchannel("是的是的！")
    assert not is_backchannel("好的，帮我查一下。")


# --------------------------------------------------------------- 问句上下文


def test_question_context_only_affects_idle_lane():
    """AI 上句是问句：空闲期「嗯」是回答（REAL），出声期仍然只是附和。"""
    j = mk()
    j.note_ai_sentence("你要我继续讲吗？")
    assert j.classify("嗯", lane="idle") == (Verdict.REAL, "answer")
    assert j.classify("嗯", lane="barge", voice_ms=900)[0] is Verdict.BACKCHANNEL
