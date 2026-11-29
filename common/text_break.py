"""text_break.py — 中文断句单元 / 长段自然折行（展示层排版用）。

基础逻辑复制自 CJK 断行参考实现 的
`_STRONG_END` / `_WEAK_END` / `_QUOTE_OPEN` / `_QUOTE_CLOSE` /
`split_zh_units` / `soft_break_zh`。
本仓差异：括号组（（）/【】/〔〕）整体保护并独立成段（动作描写不按逗号切开），
源仓只保护引号。不引入整包：本仓只用到这一组纯函数；行为变更以本仓为准，
若将来用到 3 个以上 text-utils 函数，再整体改成钉 tag 的私有依赖。

纯函数、stdlib-only：无 IO、无网络、无副作用。
"""
from __future__ import annotations

import re

# ===== 引号感知断句单元 / 中文自然折行 =====
# 断句标点：句尾级（强）/ 句中级（弱）
_STRONG_END = "。！？；…"
_WEAK_END = "，、—,;"
_QUOTE_OPEN = {'"', "“", "「", "『"}
_QUOTE_CLOSE = {'"', "”", "」", "』"}
# 本仓差异（2026-11-05）：圆括号/方括号包裹的动作描写是一个整体，
# 括号内不按强弱标点切开，整组独立成段（源仓 cjk.py 只保护引号）。
_PAREN_OPEN = {"（": "）", "【": "】", "〔": "〕"}
_PAREN_CLOSE = {"）", "】", "〕"}


def split_zh_units(text: str) -> list[str]:
    """把一段中文按「断句单元」切分：引号内/括号内的标点不切，整组同段。

    返回的单元列表字符串拼接回 text（相邻单元在原串中是紧邻的）。规则：
    - 引号内遇句尾标点 → 不切段，继续吸纳直到碰到闭引号（一句话带引号整体）。
    - 括号组（（）/【】/〔〕）→ 整组单独成为一个单元，前后都断（动作描写不与其他文字粘连）。
    - 引号外遇句尾标点 → 单元结束（含该标点）。
    - 引号外遇弱标点（，、…）→ 同样可作后备断点。
    """
    if not text:
        return []
    units = []
    buf = []
    in_quote = False
    quote_open_char = None
    paren_close_char = None
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        # 先判闭引号（ASCII " 同属开/闭集合，须先走闭合）：
        # 仅在已开引号且此字符为匹配闭口时闭合
        if ch in _QUOTE_CLOSE and quote_open_char is not None:
            paired = (quote_open_char == "「" and ch == "」"
                      or quote_open_char == "『" and ch == "』"
                      or quote_open_char == "“" and ch == "”"
                      or quote_open_char == '"' and ch == '"')
            if paired:
                buf.append(ch)
                quote_open_char = None
                in_quote = False
                i += 1
                continue
        if paren_close_char is not None:
            # 括号组内：一律吸收，直到匹配闭括号；整组单独成单元
            buf.append(ch)
            if ch == paren_close_char:
                units.append("".join(buf))
                buf = []
                paren_close_char = None
            i += 1
            continue
        if ch in _QUOTE_OPEN:
            if quote_open_char is None:
                in_quote = True
                quote_open_char = ch
                buf.append(ch)
                i += 1
                continue
            # 已在引号内，遇不相配的开括记号 → 视为内部字面量（保持现状）
            buf.append(ch)
            i += 1
            continue
        if in_quote:
            # 引号内：句尾标点吸收不切（一句话连引号整体）
            buf.append(ch)
            i += 1
            continue
        if ch in _PAREN_OPEN:
            # 括号组开始：前面的文字先收尾，整组独立成段
            if buf:
                units.append("".join(buf))
                buf = []
            buf.append(ch)
            paren_close_char = _PAREN_OPEN[ch]
            i += 1
            continue
        # 引号外 / 括号外
        buf.append(ch)
        if ch in _STRONG_END or ch in _WEAK_END:
            units.append("".join(buf))
            buf = []
        i += 1
    if buf:
        units.append("".join(buf))
    return units


def _is_paren_group(line: str) -> bool:
    """整行就是一个完整括号组（用于豁免「≤4 字碎行并入上一行」）。"""
    return bool(line) and line[0] in _PAREN_OPEN and line[-1] in _PAREN_CLOSE


# ===== 列表/编号结构识别（2026-11-11）=====
# 折行器不认识列表：按 42 字贪心切会把「4、」留在行尾、条目甩到下一行，
# 看起来像序号乱序。命中列表结构时只做空行适配，不再按字数折行。
_LIST_LINE = re.compile(
    r"^\s*(?:\d{1,2}\s*[.、)）](?!\d)|[-*•]\s|#{1,6}\s|[一二三四五六七八九十]{1,3}、)"
)
_LIST_INLINE = re.compile(r"(?<![\d.])\d{1,2}\s*[.、)）](?!\d)")


def _looks_like_list(text: str) -> bool:
    """是否已是排好的列表：行首编号/项目符号，或单行内出现 ≥2 个编号。"""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if any(_LIST_LINE.match(ln) for ln in lines):
        return True
    return len(_LIST_INLINE.findall(text)) >= 2


def soft_break_zh(text: str, width: int = 42) -> str:
    """长段自然断行（报卡/定场/进场共用观感）。

    对话感知：引号内句尾点会被整体吸纳——闭合引号永不甩行首。
    段落空行分隔（\\n\\n）：微信 iLink 气泡不渲染单换行 \\n，只有空行 \\n\\n 才显示为换行。
    防空洞段：≤4 字的节拍碎行（…/……/嗯。/好了。）空格并入上一行。
    """
    text = (text or "").strip()
    if not text:
        return ""
    if _looks_like_list(text):
        # 列表已经由模型排好：只做空行适配，不再按字数折行，
        # 否则「4、」会被留在行尾、条目甩到下一行（2026-11-11 百度热搜实测）。
        return "\n\n".join(ln.strip() for ln in text.splitlines() if ln.strip())
    out = []
    for para in text.splitlines():
        line = para.strip()
        if not line:
            continue
        units = split_zh_units(line)
        # 把 unit 贪心装行：能装下就装，装不下开新行；括号组的动作描写独占一段
        cur = ""
        for u in units:
            if not u:
                continue
            if _is_paren_group(u):
                if cur:
                    out.append(cur)
                    cur = ""
                out.append(u)
                continue
            if not cur:
                cur = u
            elif len(cur) + len(u) <= width:
                cur += u
            else:
                if cur:
                    out.append(cur)
                cur = u
        if cur:
            out.append(cur)
    # 尾部防御：任何行首悬挂明确闭合引号（」』” —” 不参与，因 ASCII “ 开闭兼用，
    # 行首 " 可能是合法开场引号）则吸收进上一行（绝对红线）。
    _AMBIGUOUS = '"'
    final = []
    for ln in out:
        while ln and ln[0] in (_QUOTE_CLOSE - {_AMBIGUOUS}) and final:
            final[-1] += ln[0]
            ln = ln[1:]
        # 节拍碎行并入：≤4 字短行（省略号/应答词）空格接上一行，防空行聚段孤立成空洞段；
        # 括号组豁免——动作描写再短也独占一段
        if final and ln and len(ln) <= 4 and not _is_paren_group(ln):
            final[-1] += " " + ln
            continue
        final.append(ln)
    # 段落空行分隔：iLink 只渲染空行（\n\n）为换行，单 \n 吃成空格
    return "\n\n".join(final)
