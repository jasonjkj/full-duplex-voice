"""分句器（提炼自 demo split_sentences，参数全配置化；spec §6.2）。

规则：换行折叠（不当句界）+ 标点切（delimiters 字符类）+ 超长句在逗号处强切
（hard_wrap_chars，跳过 `【…】` / `（…）` 区间）+ final flush + 短句不吐（min_chars 以下的碎片攒着等下文）。
"""
from __future__ import annotations

import re

DEFAULTS = {
    "delimiters": "。！？!?；;…\n",
    "min_chars": 3,
    "hard_wrap_chars": 26,
    "comma": "，,",
}

#: 换行前出现这些字符时，换行直接删（避免折成「～，」这种叠标点）。
#: 右括号也算：`【动作】\n台词` 若折成逗号，动作块被 clean 剥掉后会留下句首逗号。
_AFTER_PUNCT = set("。！？!?；;…～~，,、：:】〕」』］）)")


def _fold_newlines(text: str) -> str:
    """把换行折成逗号（前一字已是标点则删掉），换行不再当句界（2026-11-08）。

    模型拿换行分段是排版行为，不是韵律；`\\n` 当切句符会切出「亲亲」这种
    超短句（实测 12 轮 32 句里 5 句 ≤3 字）。折叠对整段幂等，流式下
    delta 边界处的换行也能靠「已折叠的前文 + 新 delta」正确判断。
    """
    if "\n" not in text and "\r" not in text:
        return text
    out: list[str] = []
    for ch in text:
        if ch == "\r":
            continue
        if ch != "\n":
            out.append(ch)
            continue
        while out and out[-1] in " \t":     # 行尾空白不进正文
            out.pop()
        if out and out[-1] not in _AFTER_PUNCT:
            out.append("，")
    return "".join(out)


def _protected_spans(s: str) -> list[tuple[int, int]]:
    """`【…】` / `（…）` 区间（未闭合则保护到末尾），强切点不得落在其中。"""
    pairs = {"【": "】", "（": "）", "(": ")"}
    spans: list[tuple[int, int]] = []
    stack: list[tuple[str, int]] = []
    for i, ch in enumerate(s):
        if ch in pairs:
            stack.append((ch, i))
        elif stack and ch == pairs[stack[-1][0]]:
            _, start = stack.pop()
            spans.append((start, i))
    for _, start in stack:                  # 未闭合的开括号保护到末尾
        spans.append((start, len(s)))
    return spans



class SentenceSplitter:
    def __init__(self, cfg: dict | None = None):
        c = dict(DEFAULTS)
        c.update({k: v for k, v in (cfg or {}).items() if k in DEFAULTS})
        self.delim_re = re.compile("[" + re.escape(c["delimiters"]) + "]+")
        self.min_chars = int(c["min_chars"])
        self.hard_wrap = int(c["hard_wrap_chars"])
        self.commas = c["comma"]
        self._buf = ""

    def split(self, buf: str, final: bool = False) -> tuple[list[str], str]:
        buf = _fold_newlines(buf)
        out: list[str] = []
        start = 0
        for m in self.delim_re.finditer(buf):
            seg = buf[start:m.end()].strip()
            if len(seg) >= self.min_chars:
                out.append(seg)
                start = m.end()
        rest = buf[start:]
        spans = _protected_spans(rest)
        while len(rest) >= self.hard_wrap:
            limit = min(self.hard_wrap - 2, len(rest))
            # 取窗口内「最后一个不在动作块/括号旁白里的逗号」；没有就等更多文本（不能硬切进去）
            idx = max((i for i in range(6, limit)
                       if rest[i] in self.commas
                       and not any(a <= i <= b for a, b in spans)), default=-1)
            if idx > 0:
                out.append(rest[:idx + 1].strip())
                rest = rest[idx + 1:]
                spans = _protected_spans(rest)
            else:
                break
        if final and rest.strip():
            out.append(rest.strip())
            rest = ""
        return out, rest

    # ---- 增量用法（LLM 流式 delta 喂入）----
    def feed(self, delta: str) -> list[str]:
        out, self._buf = self.split(self._buf + delta, final=False)
        return out

    def final(self) -> list[str]:
        out, self._buf = self.split(self._buf, final=True)
        return out


def split_sentences(buf: str, final: bool = False, cfg: dict | None = None):
    return SentenceSplitter(cfg).split(buf, final)
