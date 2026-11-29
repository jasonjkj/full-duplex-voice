"""打断裁决域直连单测（barge.py 的公开接口，不经 Session 后门）。

2026-11-06 补：拆分后新模块原先只被 `Session` 的委托面间接覆盖，
`min_pcm_bytes` 从未执行过。这里按模块自身的契约钉住关键分支。
"""
from __future__ import annotations

from session.core.barge import BARGE_SR, BargeJudge
from session.core.turngate import Verdict, echo_norm


def make_judge(keywords: list[str] | None = None) -> BargeJudge:
    return BargeJudge(keywords=keywords or ["打断"], min_audio_s=0.3)


def test_min_pcm_bytes_is_min_audio_s_at_16k_mono_16bit():
    """最短音频字节数 = 秒数 × 16k × 2（0.3s → 9600 字节）。"""
    assert make_judge().min_pcm_bytes() == int(0.3 * BARGE_SR) * 2 == 9600


def test_echo_wins_over_keyword():
    """回声闸先于关键词：整句外放回声即使含关键词，也不能自打断。"""
    j = make_judge()
    j.note_ai_sentence("你可以打断我。")
    assert j.classify("你可以打断我", lane="barge", voice_ms=900) == (
        Verdict.ECHO, "echo")


def test_short_keyword_not_swallowed_by_echo():
    """短于 4 字一律不算回声：用户说的「打断」即使与 AI 文本同字也必须命中。"""
    j = make_judge()
    j.note_ai_sentence("你可以打断我。")
    assert j.classify("打断", lane="barge") == (Verdict.REAL, "keyword:打断")


def test_returns_first_matching_keyword_or_none():
    j = make_judge(["打断", "停下"])
    assert j.classify("你好呀", lane="barge")[0] is not Verdict.REAL
    assert j.classify("停下吧，别念了", lane="barge") == (Verdict.REAL, "keyword:停下")


def test_keyword_only_hits_at_sentence_start():
    """命令词只认开头（2026-11-14）：句中提到「打断」不再停 AI。

    「你别打断我」「它老是打断我」是内容，不是命令；后者还会被当成一轮问题。
    """
    j = make_judge(["打断", "停下"])
    for said in ("我们停下吧", "你别打断我", "它老是打断我", "这个打断逻辑要改"):
        verdict, detail = j.classify(said, lane="barge", voice_ms=900)
        assert detail != f"keyword:打断" and not detail.startswith("keyword:"), said
    # 开头命中：后面跟多少字都不影响（「停下来」「打断我」是真实说法）
    assert j.classify("打断我一下", lane="barge") == (Verdict.REAL, "keyword:打断")
    assert j.classify("停下来", lane="barge") == (Verdict.REAL, "keyword:停下")


def test_keyword_tolerates_one_leading_filler():
    """允许一个前导语气词 + 标点（「嗯，打断」），但只一个。"""
    j = make_judge(["打断"])
    assert j.classify("嗯，打断", lane="barge") == (Verdict.REAL, "keyword:打断")
    assert j.classify("那个 打断，讲个笑话", lane="barge") == (Verdict.REAL, "keyword:打断")
    assert j.classify("嗯那个打断", lane="barge")[1] != "keyword:打断"


def test_english_keywords_are_case_insensitive():
    """英文命令词（stop / cancel）按 casefold 比较。"""
    j = make_judge(["stop", "cancel"])
    assert j.classify("Stop，别念了", lane="barge") == (Verdict.REAL, "keyword:stop")
    assert j.classify("CANCEL", lane="barge") == (Verdict.REAL, "keyword:cancel")
    assert j.classify("please stop", lane="barge")[1] != "keyword:stop"


def test_strip_keywords_startswith_branch():
    """开头命中：直接砍掉前缀，再清尾部标点空白。"""
    assert BargeJudge.strip_keywords("打断，帮我讲个笑话", ["打断"]) == "帮我讲个笑话"


def test_strip_keywords_also_drops_leading_filler():
    """前导语气词与命令词一起剥掉，残留请求才干净。"""
    assert BargeJudge.strip_keywords("嗯，打断，帮我讲个笑话", ["打断"]) == "帮我讲个笑话"


def test_strip_keywords_leaves_mid_sentence_occurrence_alone():
    """句中出现的同词不剥：新判定下它根本不是命中，剥了会吞用户内容。"""
    assert BargeJudge.strip_keywords("帮我讲个笑话，打断打断", ["打断"]) == "帮我讲个笑话，打断打断"


def test_note_ai_sentence_keeps_only_recent_two():
    """回声基准只保留最近两句（不拿整轮全文比对）。"""
    j = make_judge()
    for sent in ("第一句。", "第二句。", "第三句。"):
        j.note_ai_sentence(sent)
    assert j.ai_recent_sentences == ["第二句。", "第三句。"]


def test_note_hit_dedupes_and_take_hits_clears():
    """同一关键词反复命中只入列一次；take_hits 取走后清零。"""
    j = make_judge()
    j.note_hit("打断")
    j.note_hit("打断")
    assert j.hits == ["打断"]
    assert j.take_hits() == ["打断"]
    assert j.hits == []


def test_reset_clears_hits_and_echo_baseline():
    j = make_judge()
    j.note_hit("打断")
    j.note_ai_sentence("你说吧。")
    j.reset()
    assert j.hits == []
    assert j.ai_recent_sentences == []


def test_echo_norm_drops_emoji_punct_and_space():
    """归一化只留中英数字：基准是展示文本（含 emoji），转写是朗读文本（无 emoji）。"""
    assert echo_norm("你可以😊打断我。") == "你可以打断我"
    assert echo_norm("") == ""
