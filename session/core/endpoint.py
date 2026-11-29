"""判停语义判据（二期-3）：**只看 ASR partial 的结尾**判断「这句说完了没」。

为什么单独一个文件：VAD 只掌握物理量（静音多长），拿不到文本；文本在 session 手里。
这条判据必须零 IO / 零 ws / 零状态，才能在 VAD 的每一帧里被同步调用。
纪律：**语义只能提前收句，不能取消上限**（上限在 VAD 的 `endpoint_max_ms`）。
"""
from __future__ import annotations

#: 句末标点：出现即可判「说完」
_TERMINAL = "。！？!?"
#: 拖长音 / 省略号：语义上是欲言又止，判「还没说完」
_CONTINUATION = "…—～~"
#: 句尾语气词：中文里天然收句
_PARTICLES = frozenset("了吗吧呢啊呀啦哦嘛呗哈咯的嘞呐")
#: 连接词收尾 = 明显还要往下说（哪怕 ASR 顺手补了个标点）
_CONNECTORS = ("然后", "就是", "因为", "所以", "但是", "不过", "而且", "那个",
               "还有", "反正", "于是", "接着", "呃", "比如说", "另外")
#: 成对引号/括号：ASR 常把「」跟在句末，判之前先剥掉
_CLOSERS = " \t\r\n\"'”’」』）》）)]"
#: 判断收句前从尾部剥掉的弱标点（不是句末信号）
_WEAK_PUNCT = "。！？!?；;，,、"


def ends_utterance(text: str) -> bool | None:
    """这句 partial 看起来说完了吗？

    True = 按 `endpoint_min_ms` 提前收句；False = 还没说完，等上限兜底；
    **None = 判据无信息**（ASR 还没出字）→ VAD 退回 `silence_ms` 单窗，与改造前一致。

    顺序（改顺序会改变语义，别顺手挪）：
    空 → 剥引号/括号 → 拖长音（未完）→ 连接词（未完）→ 两字以内（完）
    → 句末标点（完）→ 语气词（完）→ 其余（未完，等上限兜底）。
    """
    s = (text or "").strip()
    if not s:
        # ASR 一个字都没出：判据没有信息，不能据此提前收句（否则 ASR 慢时反而更早切）
        return None
    s = s.rstrip(_CLOSERS)
    if not s:
        return None
    if s[-1] in _CONTINUATION:
        return False
    core = s.rstrip(_WEAK_PUNCT)
    if not core:
        return True
    if core.endswith(_CONNECTORS):
        return False
    if len(core) <= 2:
        # 两字以内且不是连接词（「好」「嗯」「好的」「打断」）＝ 一整句。
        # 不完整的两字片段（如「今天」）也放行——改造前的 800ms 单窗同样会收，
        # 这里只是提前 300ms，不是新引入的一类误判。
        return True
    if s[-1] in _TERMINAL:
        return True
    return s[-1] in _PARTICLES
