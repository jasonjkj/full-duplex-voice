"""入句闸：**所有入口共用同一个「这句用户话该不该当真」的判定**（2026-11-14）。

判定真源只在这里。partial / 收句 / 整句 / 暂停裁决窗 / 空闲期五条路径都调 `classify`，
`barge.py` 只保留状态（回声基准、关键词命中记录）与 `GateContext` 组装。

纪律：
- 纯函数、无 IO、无全局状态：表驱动可单测。
- 判定顺序固定（空格 → 回声 → 关键词 → 附和 → 问句回答 → 时长闸 → 字数闸 → 默认），
  顺序改不得：回声优先于关键词，否则 AI 说「你可以打断我」会自己打断自己。
- `detail` 是稳定契约：`"keyword:<词>"` / `"voice:<ms>ms/<字数>字"` / `"echo"` /
  `"backchannel"` / `"answer"` / `"short"` / `"few_chars"` / `"empty"` / `"text"`。
  误打断续播只认 `detail.startswith("voice:")`。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum

# 外放回声判定：短于 4 个字的转写不可能是「AI 整句」的子串，一律按真人输入处理
# （否则用户只说「打断」时会被 AI 文本里的同字吞掉关键词）。比对范围也只限最近两句，
# 不拿整轮全文做子串匹配（那会把用户复述早些句子误杀）。
ECHO_MIN_CHARS = 4
ECHO_RECENT_SENTENCES = 2

# 实义判据：语气词单字不算内容，附和词整句不算打断。
# 白话：只「嗯」一声、只「对」一下 = 你在听，不是你要说话。
FILLER_CHARS = frozenset("嗯啊哦噢哎诶唉唔呃额呀哈")
BACKCHANNEL_WORDS = frozenset({
    "嗯", "啊", "哦", "噢", "哎", "诶", "唉", "唔", "呃", "额",
    "对", "好", "行", "是", "嗯嗯", "对对", "好的", "好嘞", "是的",
    "对啊", "好啊", "行啊", "嗯对", "确实", "没错", "可以",
})
# 附和词里允许和语气词混搭的「表态字」（「嗯对」「对啊」）
BACKCHANNEL_EXTRAS = frozenset("对好行是")
# 附和声长度上限：超过这个长度的句子一定带了实义内容，不再按附和处理。
BACKCHANNEL_MAX_CHARS = 12

# 命令词前允许出现的一个语气词（「嗯，打断」「那个，停一下」）。
# 只容忍一个、且必须紧跟命令词：再多就是内容而不是命令，也避免把「嗯那个……」
# 扫成无限前缀，让句中提及命令词的说法混进来。
FILLER_PREFIX_WORDS = ("嗯", "啊", "哦", "哎", "诶", "呃", "那个", "就是", "好")
# 命令词前后的分隔符（比较时跳过；中文命令常带标点：「打断，讲个笑话」）。
_CMD_SEP = frozenset(" \t\r\n，,。.！!？?、；;：:…~～—-")

LANE_BARGE = "barge"   # partial / 收句 / 整句 / 暂停裁决窗：AI 在出声或思考
LANE_IDLE = "idle"     # 空闲期收句：没有音频可停，也不启用时长/字数闸


class Verdict(str, Enum):
    REAL = "real"
    ECHO = "echo"
    BACKCHANNEL = "backchannel"
    NOISE = "noise"


@dataclass(frozen=True)
class GateContext:
    """判定所需的全部外部状态（只读快照，函数内不回头读 Session/BargeJudge）。"""
    keywords: tuple[str, ...] = ()
    ai_recent: tuple[str, ...] = ()      # 最近两句真正下发过音频的 AI 文本
    min_voice_ms: int = 500
    min_text_chars: int = 2
    ai_asked_question: bool = False      # 仅 idle lane 使用


def echo_norm(t: str) -> str:
    """回声比对前的归一化：只留中英数字，emoji / 标点 / 空白一律丢弃。

    基准记的是**展示文本**（含 emoji），ASR 转写的是**朗读文本**（TTS 清洗后没有 emoji）。
    两边不归一化直接比子串，emoji 夹在句中（「你可以😊打断我。」）就会 `norm in said` 为假
    → 回声闸漏判 → AI 自己打断自己，还把 AI 的话当用户字幕上屏（2026-11-05 实测坑）。
    """
    return re.sub(r"[\W_]+", "", t or "")


def real_chars(norm: str) -> int:
    """实义字数：只数中英数字，扣掉语气词与标点（「嗯…那个」→ 2 字）。"""
    return sum(1 for c in (norm or "")
               if c.isalnum() and c != "_" and c not in FILLER_CHARS)


def is_backchannel(norm: str) -> bool:
    """附和声：整句由语气词/表态字构成（可重复）。「嗯」「好的」「好的好的」→ True。

    只看 `len<=3` 会漏掉「好的好的」「是的是的」这类重复附和：它们同样不是提问，
    却会被挂起队列当成一轮问题。这里改成**逐段切分**：整句都能切成 ≤3 字的附和单元
    才算附和；出现任何一个实义字（「好，我知道了」）即否。
    """
    n = echo_norm(norm)      # 先归一：生产 ASR 输出带标点（「好的好的。」），不剥标点会漏判
    if not n:
        return False
    if n in BACKCHANNEL_WORDS:
        return True
    if len(n) > BACKCHANNEL_MAX_CHARS:
        return False          # 太长不可能是单纯附和（避免把整句话误判成附和）
    i = 0
    while i < len(n):
        for size in (3, 2, 1):
            piece = n[i:i + size]
            if len(piece) != size:
                continue
            if piece in BACKCHANNEL_WORDS or all(
                    c in FILLER_CHARS or c in BACKCHANNEL_EXTRAS for c in piece):
                i += size
                break
        else:
            return False      # 这一段既不是附和词也不是语气/表态字
    return True


def _skip_sep(text: str, i: int) -> int:
    """跳过空白与标点，返回下一个有效字符下标。"""
    while i < len(text) and (text[i].isspace() or text[i] in _CMD_SEP):
        i += 1
    return i


def command_span(text: str, keyword: str) -> tuple[int, int] | None:
    """命令词在原文中的区间 `(0, 结束下标)`；不命中返回 None。

    **判定口径（2026-11-14 拍板）= 业界语音命令词的做法：命令词必须在开头**，
    前面只允许空白/标点和一个语气词。句中顺带提到不算命令——原先的 `kw in norm`
    会让「你别打断我」「它老是打断我」「这个打断逻辑要改」把 AI 停掉。

    后面不卡边界：中文没有词边界，「停下来」「打断我」「暂停一下」都要能命中。
    英文按 casefold 比较（`Stop` / `STOP` 同命令）。

    返回起点固定为 0：调用方按区间切片时会连同前导语气词/标点一起剥掉。
    """
    t = text or ""
    k = (keyword or "").strip()
    if not t or not k:
        return None
    low, kl = t.casefold(), k.casefold()
    i = _skip_sep(t, 0)
    if low.startswith(kl, i):
        return 0, i + len(k)
    for filler in FILLER_PREFIX_WORDS:
        if low.startswith(filler, i):
            j = _skip_sep(t, i + len(filler))
            if low.startswith(kl, j):
                return 0, j + len(k)
            break      # 只容忍一个语气词，不继续往后找
    return None


def keyword_hit(text: str, keyword: str) -> bool:
    """这句话是不是「以该命令词开头」的显式打断命令。"""
    return command_span(text, keyword) is not None


def _echo_hit(norm: str, recent: tuple[str, ...]) -> bool:
    """`norm` 是不是外放回声：只跟最近两句比，且短转写（<4 字）一律不算回声。

    **两侧都先过 `echo_norm`**：基准是展示文本（含 emoji），转写是朗读文本（无 emoji），
    不归一化就会漏判。长度下限按归一化后的字数算。
    """
    n = echo_norm(norm)
    if len(n) < ECHO_MIN_CHARS or not recent:
        return False
    said = "".join(echo_norm(s) for s in recent)
    return bool(said) and n in said


def classify(norm: str, *, lane: str, voice_ms: int = 0,
             ctx: GateContext) -> tuple[Verdict, str]:
    """判定这句用户话的性质。`lane` ∈ {barge, idle}；`voice_ms` 只对 barge lane 有意义。"""
    if not echo_norm(norm):
        return Verdict.NOISE, "empty"
    if _echo_hit(norm, ctx.ai_recent):
        return Verdict.ECHO, "echo"
    for kw in ctx.keywords:
        if keyword_hit(norm, kw):
            return Verdict.REAL, f"keyword:{kw}"
    if is_backchannel(norm):
        if lane == LANE_IDLE and ctx.ai_asked_question:
            return Verdict.REAL, "answer"
        return Verdict.BACKCHANNEL, "backchannel"
    if lane == LANE_IDLE:
        # 空闲期不启用时长/字数闸：短指令（「走」「停」）不能被吞。
        return Verdict.REAL, "text"
    if voice_ms < ctx.min_voice_ms:
        return Verdict.NOISE, "short"
    chars = real_chars(norm)
    if chars < ctx.min_text_chars:
        return Verdict.NOISE, "few_chars"
    return Verdict.REAL, f"voice:{voice_ms}ms/{chars}字"
