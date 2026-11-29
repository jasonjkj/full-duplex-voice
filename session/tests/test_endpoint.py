"""判停语义判据单测（二期-3）：`ends_utterance()` 是纯函数，只看 partial 结尾。

返回三态：True=说完了 / False=还没说完 / None=判据无信息（ASR 没出字）。
"""
import pytest

from session.core.endpoint import ends_utterance


@pytest.mark.parametrize("text", [
    # 句末标点
    "今天天气不错。", "你到底去不去？", "太好了！",
    # 句尾语气词
    "行吧", "就这样了", "为什么呢", "走吧", "好呀", "对啦",
    # 两字以内且不是连接词 = 一整句（含不完整片段：800ms 单窗原本也会收，只是早 300ms）
    "好", "嗯", "好的", "对啊", "打断", "今天",
    # 引号/括号收尾要先剥掉再判
    "他说「好的」",
])
def test_reports_complete(text):
    assert ends_utterance(text) is True


@pytest.mark.parametrize("text", [
    # 连接词收尾 = 明显还要说（即便带了标点）
    "然后", "因为", "所以", "但是", "那个", "还有", "就是", "然后。",
    # 拖长音/省略号 = 还没说完
    "我想想……", "嗯—",
    # 普通未完句
    "帮我看看这个", "我觉得", "我先去开会；",
])
def test_reports_incomplete(text):
    assert ends_utterance(text) is False


@pytest.mark.parametrize("text", ["", "   "])
def test_reports_no_information(text):
    """ASR 还没出字 → 不许据此提前收句（否则 ASR 慢时反而比改造前更早切）。"""
    assert ends_utterance(text) is None
