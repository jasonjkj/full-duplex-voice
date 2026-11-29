"""common/tests/test_text_break.py — 展示层折行单测。

用例逐字复制自 text-utils v0.4.0 `tests/test_cjk.py`
（soft_break_zh / split_zh_units 两组），确保复制过来的行为与源仓逐条一致。
"""
from common.text_break import soft_break_zh, split_zh_units


def test_split_zh_units_basic():
    assert split_zh_units("你好。世界！") == ["你好。", "世界！"]


def test_split_zh_units_keeps_quote_whole():
    assert split_zh_units("他说：“你好。”") == ["他说：“你好。”"]


def test_split_zh_units_empty():
    assert split_zh_units("") == []


def test_soft_break_zh_empty_and_short():
    assert soft_break_zh("") == ""
    assert soft_break_zh("你好世界") == "你好世界"


def test_soft_break_zh_breaks_between_units():
    assert soft_break_zh("今天天气不错。我们出去玩吧！", width=8) == "今天天气不错。\n\n我们出去玩吧！"


def test_soft_break_zh_quote_not_split():
    assert soft_break_zh("他说“今天天气真好”，然后我们回家。", width=8) == "他说“今天天气真好”，\n\n然后我们回家。"


def test_soft_break_zh_paragraphs_with_blank_lines():
    assert soft_break_zh("第一段内容。\n\n第二段内容。") == "第一段内容。\n\n第二段内容。"


def test_split_zh_units_keeps_paren_whole():
    assert split_zh_units("（凑近，声音轻轻的，带着点温柔的调子）你好。") == [
        "（凑近，声音轻轻的，带着点温柔的调子）",
        "你好。",
    ]


def test_soft_break_zh_paren_group_own_line():
    text = "（凑近，声音轻轻的，带着点温柔的调子）我会唱歌呀～那首《再别康桥》好不好？"
    assert soft_break_zh(text) == (
        "（凑近，声音轻轻的，带着点温柔的调子）\n\n"
        "我会唱歌呀～那首《再别康桥》好不好？"
    )


def test_soft_break_zh_short_paren_not_merged():
    assert soft_break_zh("上一句说完了。\n\n（笑）", width=4) == "上一句说完了。\n\n（笑）"


def test_soft_break_zh_short_rhythm_line_merges():
    assert soft_break_zh("第一段完整内容。\n\n嗯。", width=4) == "第一段完整内容。 嗯。"


# ===== 本仓新增（2026-11-11）：列表/编号结构不参与 42 字折行 =====
# 折行器不认识列表，会把「4、」留在行尾、条目内容甩到下一行，看起来像排序乱了。

def test_soft_break_zh_inline_list_not_wrapped():
    text = ("今天百度热搜前五：1、某地暴雨预警升级，2、某明星官宣新剧，"
            "3、某游戏今日公测，4、某品牌发布新机，5、某球队逆转夺冠")
    assert soft_break_zh(text, width=20) == text


def test_soft_break_zh_list_marker_not_orphaned():
    text = "热搜：1、暴雨预警升级，2、明星官宣新剧，3、游戏今日公测，4、新机发布"
    out = soft_break_zh(text, width=12)
    assert out == text
    for line in out.split("\n"):
        assert not line.rstrip().endswith(("、", "，", ",", ";", "；"))


def test_soft_break_zh_multiline_list_keeps_items():
    text = "1. 暴雨预警\n2. 明星官宣\n3. 游戏公测"
    assert soft_break_zh(text) == "1. 暴雨预警\n\n2. 明星官宣\n\n3. 游戏公测"
