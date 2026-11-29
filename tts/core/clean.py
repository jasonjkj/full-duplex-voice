"""TTS 文本清洗（提炼自 demo clean_for_tts）：去 Markdown 符号 + 滤无可读字符句。

**为什么清洗要能被「按环」调用**（2026-10-31 加）：
情绪标签（如 `[开心]`）剥不剥，取决于**这一句最终落到哪一环** ——
火山 lane 认内联标签，edge lane 会把方括号当字念出来。
所以 `strip_tags` 是每环裁决的结果，不是全局开关：
引擎在**选定这一环之后、投喂之前**调用本函数，而不是进链前统一洗一次
（详见 `common/emotion_policy.py` 红线 1、3）。

标签只认**句首/句尾**位置：正文里出现正常的方括号（如「见[注1]」）不该被误剥。

**不可朗读内容一律去掉**（2026-11-02 加）：现实事故是 Gateway 侧人设鼓励用
微信小表情 / 颜文字，模型真会吐 `😏`、`(￣▽￣)~*`、`[微笑]`、`![cat](x.gif)`
—— 这些进 TTS 会被逐字念出来（或念成一串怪符号）。它们不是「情绪标签」，
跟语言能力无关，所以**不挂在 strip_tags 开关上**，任何 lane 都先剥干净。
只剥明确不可朗读的符号/占位词，正常中文与 `[注1]` 这类正文方括号不碰。
"""
from __future__ import annotations

import re

_MD = re.compile(r"[*_`#>]")
# 可读字符 = 中英数字；纯引号/括号/标点的句子不可读。
# 实测坑：LLM 回复混进裸引号 '"' 成一句 → edge 拒收（NoAudioReceived）
# → 兜底层把引号合成出 9.8KB 怪声（用户听到「很奇怪的一段」）。
_SPEAKABLE = re.compile(r"[0-9A-Za-z一-鿿㐀-䶿]")

_HAN = re.compile(r"[一-鿿㐀-䶿]")

# ── 不可朗读内容 ─────────────────────────────────────────────────────────
#: emoji / 装饰符号 / 变体选择符 / ZWJ / 肤色修饰 / 国旗（区域指示符）。
#: 按 Unicode 区块整段清，避免维护一张永远漏项的表情表。
_EMOJI = re.compile(
    "["
    "\U0001F000-\U0001FAFF"      # 麻将/扑克/象形/交通/补充符号（含肤色、国旗）
    "\U00002600-\U000027BF"      # 杂项符号 + 装饰符号（☀ ✅ ✈ ⚡）
    "\U00002B00-\U00002BFF"      # 箭头与图形符号
    "\U00002300-\U000023FF"      # ⌚ ⏰ ⌛ 等技术符号
    "\U000025A0-\U000025FF"      # 几何图形（▶ ▪ ◆）
    "\U00002190-\U000021FF"      # 箭头（→ ← ⇒）
    "\U00002900-\U0000297F"
    "\U00003030\U0000303D\U00003297\U00003299"
    "\U000000A9\U000000AE\U00002122\U00002139\U0000203C\U00002049"
    "\U0000FE00-\U0000FE0F"      # 变体选择符（️）
    "\U000E0100-\U000E01EF"      # 变体选择符补充
    "\U0000200B-\U0000200F"      # 零宽字符 / 方向标记
    "\U00002060-\U0000206F"      # 不可见格式符
    "\U0000FEFF"
    "\U0000200D\U000020E3"       # ZWJ / keycap
    "]+"
)

#: 颜文字残渣：几乎不会出现在正常中文里的装饰字符，全局清掉。
_DECOR = re.compile(r"[￣﹏๑•̀́ㅂو¯]")

#: 括号包起来的颜文字（如 `(￣▽￣)`、`(ノ﹏ヽ)`）：正文含颜文字标记且没有汉字才算。
_KAOMOJI_HINT = set("￣▽ノヽﾉ﹏๑•̀́ㅂو✧´｀ω∀╯╰︵︶°□┻┳━╬╭╮")
_PAREN = re.compile(r"[（(][^（()）\n]{0,24}[）)]")

#: ASCII 老式表情（`^_^`、`T_T`、`:D`、`XD`……）。只看两侧不是英文/数字，中文可以贴着。
_ASCII_EMOTICON = re.compile(
    r"(?<![A-Za-z0-9])(?:"
    r"\^[_\-~oO]\^"
    r"|T[_~]T|TωT|>[_﹏]<|Q[Aa]Q|QwQ|XD|orz"
    r"|[=:;]\s?[-]?[)(\]\[DPpOo]"
    r")(?![A-Za-z0-9])",
    re.IGNORECASE,
)

#: 微信/QQ 表情占位词（方括号包着，出现在句中也要剥）。
_EMOTICON_NAMES = {
    "微笑", "撇嘴", "色", "发呆", "得意", "流泪", "害羞", "闭嘴", "睡", "大哭",
    "尴尬", "发怒", "调皮", "呲牙", "惊讶", "难过", "酷", "冷汗", "抓狂", "吐",
    "偷笑", "可爱", "白眼", "傲慢", "饥饿", "困", "惊恐", "流汗", "憨笑", "大兵",
    "骂人", "疑问", "嘘", "晕", "折磨", "衰", "骷髅", "敲打", "再见", "擦汗",
    "抠鼻", "鼓掌", "糗大了", "坏笑", "左哼哼", "右哼哼", "哈欠", "鄙视", "委屈",
    "快哭了", "阴险", "亲亲", "吓", "可怜", "菜刀", "西瓜", "啤酒", "篮球", "乒乓",
    "咖啡", "饭", "猪", "玫瑰", "凋谢", "示爱", "爱心", "心碎", "蛋糕", "闪电",
    "炸弹", "刀", "足球", "瓢虫", "便便", "月亮", "太阳", "拥抱", "强", "弱",
    "握手", "胜利", "抱拳", "勾引", "拳头", "差劲", "爱你", "比心", "赞同", "反对",
    "庆祝", "礼物", "烟花", "红包", "合十", "皱眉", "叹气", "苦涩", "裂开",
    "让我看看", "狗头", "柴犬", "猫猫", "猫咪", "摸鱼", "吃瓜", "打call", "加油",
    "点赞", "打脸", "灵机一动", "666", "OK", "NO",
}

#: 媒体/附件占位词（`[图片]`、`[GIF]`、`[语音]`……）。
_PLACEHOLDER_NAMES = {
    "表情", "表情包", "动画表情", "图片", "动图", "视频", "语音", "文件",
    "贴图", "贴纸", "红包", "转账", "位置", "名片",
}
_BRACKET = re.compile(r"[\[［]\s*([^\]］\n]{0,12})\s*[\]］]")
_ASCII_TAG = re.compile(r"[A-Za-z][A-Za-z0-9_\-]{0,15}")

#: 媒体与链接：MEDIA 标签、Markdown 图片、裸 URL 都会把路径念出来。
_MEDIA_TAG = re.compile(r"\bMEDIA:[^\s，。；！？、）】\"']+")
_MD_IMAGE = re.compile(r"!\[[^\]\n]*\]\([^)\n]*\)")
_MD_LINK = re.compile(r"\[([^\]\n]{1,64})\]\([^)\n]*\)")
_URL = re.compile(
    r"(?:https?|ftp)://[^\s（）()【】「」《》，。；！？、\"'<>]+", re.IGNORECASE)

_EMPTY_PAREN = re.compile(r"[（(]\s*[）)]")

#: 动作/神态块（语音协议）：`【…】` 整段不念，里面放动作、颜文字或任意文字都行。
_ACTION_BLOCK = re.compile(r"【[^】\n]*】")
#: 流式截断导致的未闭合 `【…`：剥到句末，避免半截动作被念出来。
_ACTION_OPEN = re.compile(r"【[^】\n]*$")

#: 模型违约写的括号动作（2026-11-13 实测）：`（轻轻嗯一声）要不要…`。
#: 只认**句首/句尾、≤12 字、且另一侧还有正文**的短括号组——整组当动作剥掉；
#: 整句就是括号旁白（`（偷偷说，其实是…）`）或段中的 `明天（周一）见` 不动。
_PAREN_ACTION_HEAD = re.compile(r"^\s*[（(][^（()）\n]{0,12}[）)]\s*(?=\S)")
_PAREN_ACTION_TAIL = re.compile(r"(?<=\S)\s*[（(][^（()）\n]{0,12}[）)]\s*$")
#: 流式截断的句首未闭合 `（…`：剥到末尾，半截动作不能念。
_PAREN_ACTION_OPEN = re.compile(r"^\s*[（(][^（()）\n]{0,12}$")

#: 段中括号动作（2026-11-16 主人拍板：括号旁白**统一不念**，A/B 档听感一致）。
#: 只认**动作词表里精确命中**的短括号组——`明天（周一）见`、`会议（2026年）改期`、
#: `讲个（笑话）` 这类正文括号必须保留（宁可多念一句，不能吞掉信息）。
#: 不做「按长度一刀切」：`（周一）` 和 `（轻笑）` 长度一样，语义完全不同。
#: 词表外的新旁白先按正文念，遇到再补词（火山那侧已关掉括号过滤，见 config
#: `additions.max_length_to_filter_parenthesis: 0`，避免双重过滤）。
_PAREN_ACTION_WORDS = frozenset({
    "笑", "轻笑", "笑了笑", "苦笑", "偷笑", "微笑", "哼笑",
    "叹气", "叹口气", "叹了口气", "叹气声",
    "顿了顿", "停了停", "停顿", "沉默", "沉默片刻", "沉吟",
    "低声", "小声", "轻声", "柔声", "温柔地", "轻声道", "压低声音",
    "无奈", "无奈地", "摇头", "点头", "皱眉", "耸肩", "眨眼", "眨眨眼",
    "哽咽", "吸了口气", "深吸一口气", "清了清嗓子", "咳嗽", "咳嗽声",
})
_PAREN_ACTION_MID = re.compile(
    r"(?<=\S)\s*[（(]\s*([^（()）\n]{1,12})\s*[）)]\s*(?=\S)")


def _drop_action_paren(m: re.Match) -> str:
    """段中括号：内容精确命中动作词表才剥，否则原样保留（正文括号不能吞）。"""
    return "" if m.group(1).strip() in _PAREN_ACTION_WORDS else m.group(0)

# ── 切句/剥除留下的残渣（2026-11-08 讲笑话实测）─────────────────────────
#: 被切句切在引号里：句首残留闭引号、句尾残留开引号。
#: 半角 `"` 不认——它无法区分开闭，误伤英文引号的风险大于收益。
_ORPHAN_CLOSE = re.compile(r"^\s*[”」』]+")
_ORPHAN_OPEN = re.compile(r"[“‘「『]+\s*$")
#: 剥掉不可朗读内容后留下的空洞：紧贴全角标点的空白（`好呀😋 ，` → `好呀，`）。
_GAP_BEFORE = re.compile(r"\s+(?=[，。！？；：、])")
_GAP_AFTER = re.compile(r"(?<=[，。！？：；、])\s+")
#: 残留引号被剥后可能露出句首标点（`” ，有没有` → `有没有`）。
_LEAD_PUNCT = re.compile(r"^\s*[，、；：]+")
#: 切句把括号旁白切成两半：段首/段尾孤立括号字符不念（内容照念）。
_EDGE_PAREN_HEAD = re.compile(r"^\s*[（()）]+")
_EDGE_PAREN_TAIL = re.compile(r"[（()）]+\s*$")


def _drop_kaomoji(m: re.Match) -> str:
    """括号里是颜文字就整段丢；`（笑）`、`（见附件）` 这类正文保留。"""
    body = m.group(0)[1:-1]
    if _KAOMOJI_HINT & set(body) and not _HAN.search(body):
        return ""
    return m.group(0)


def _drop_bracket(m: re.Match) -> str:
    """已知表情词 / 附件占位词 / 英文标签（如 `[playful]`）整段丢。

    只认白名单与「纯英文标签」；`[注1]`（含数字）、`[重点]`（正文标签）不碰。
    """
    name = m.group(1).strip()
    if not name:
        return ""
    if name in _EMOTICON_NAMES or name in _PLACEHOLDER_NAMES:
        return ""
    if name.upper() == "GIF" or _ASCII_TAG.fullmatch(name):
        return ""
    return m.group(0)

#: 情绪/语气标签：句首或句尾的方括号短语（中英括号都认，长度 1~16 防误伤长句）
_TAG_LEAD = re.compile(r"^\s*[\[［]\s*([^\]］]{1,16})\s*[\]］]\s*")
_TAG_TAIL = re.compile(r"\s*[\[［]\s*([^\]］]{1,16})\s*[\]］]\s*$")
_SPACES = re.compile(r"\s{2,}")


def claim_emotion_tag(t: str) -> tuple[str, str]:
    """认领句首/句尾的情绪标签 → `(标签内容, 去掉标签后的文本)`。

    没有标签 → `("", 原文本)`。首尾都有时只认句首（LLM 更常把标签写前面）。
    """
    m = _TAG_LEAD.match(t or "")
    if m:
        return m.group(1).strip(), _TAG_LEAD.sub("", t, count=1).strip()
    m = _TAG_TAIL.search(t or "")
    if m:
        return m.group(1).strip(), _TAG_TAIL.sub("", t, count=1).strip()
    return "", (t or "").strip()


def strip_emotion_tags(t: str) -> str:
    """剥掉句首/句尾情绪标签（正文中间的方括号不动）。

    **取舍**：这里剥的是「句首/句尾的任意短方括号」，不校验内容是不是已知 mood。
    代价是正文里的 `[注1]` 之类也可能被剥（少读几个字）；换来的是任何未知标签
    （LLM 自创的 `[笑]`、`[生气]`）都不会被念出来。**念出方括号是明显事故，少读字不是**，
    所以选前者。情绪线没配置时不会走到这里（见 `clean_for_tts` 的 strip_tags 语义）。
    """
    t = t or ""
    for _ in range(4):                      # 连续多个标签也剥干净
        t2 = _TAG_LEAD.sub("", t, count=1)
        t2 = _TAG_TAIL.sub("", t2, count=1)
        if t2 == t:
            break
        t = t2.strip()
    return t.strip()


def clean_for_tts(t: str, *, strip_tags: bool = False) -> str:
    """清洗一句待合成文本；不可读 → 返回空串（调用方直接跳过该句）。

    strip_tags=True 时额外剥掉句首/句尾的情绪标签（落到不认标签的 lane 时必须开）。
    **空白压缩只在剥标签时做**（剥完标签会留下多余空格）——不剥时保持改造前的样子，
    避免"没启用情绪线却悄悄改了文本"（pits：`[注1]` 那条）。

    不可朗读内容（emoji / 颜文字 / 表情占位词 / 图片链接 / `【】` 动作块）**始终**先剥，
    跟 strip_tags 无关：它们在任何 lane 都只会被念成怪声，不属于情绪标签。
    **括号旁白统一不念**（2026-11-16 拍板）：句首/句尾短括号本来就剥；段中只剥动作词表
    命中的（`（轻笑）`），正文括号（`（周一）` / `（2026年）`）保留，避免吞掉信息。
    """
    t = t or ""
    t0 = t
    # 语音动作协议：`【…】` 是动作/神态，整段不念；未闭合的剥到句末。
    t = _ACTION_BLOCK.sub("", t)
    t = _ACTION_OPEN.sub("", t)
    # 模型违约的括号动作：句首/句尾整组短括号旁白一并剥掉；段中只剥动作词表命中的
    # （`明天（周一）见` 这类正文括号保留），整句旁白保留。
    for _ in range(3):                      # 连续多个括组也剥干净
        t2 = _PAREN_ACTION_HEAD.sub("", t)
        t2 = _PAREN_ACTION_TAIL.sub("", t2)
        if t2 == t:
            break
        t = t2
    t = _PAREN_ACTION_OPEN.sub("", t)
    # 段中动作旁白也一律不念（词表精确命中；正文括号保留，见常量注释）。
    t = _PAREN_ACTION_MID.sub(_drop_action_paren, t)
    # 媒体与链接先剥：路径/URL 里常混着 `:` `#` 等，先处理不会被 Markdown 规则切碎。
    t = _MEDIA_TAG.sub("", t)
    t = _MD_IMAGE.sub("", t)
    t = _MD_LINK.sub(r"\1", t)              # 普通链接只留可见文字
    t = _URL.sub("", t)
    # 表情类：先括号颜文字（整段），再 emoji/残渣，最后方括号占位词。
    t = _PAREN.sub(_drop_kaomoji, t)
    t = _EMOJI.sub("", t)
    t = _DECOR.sub("", t)
    t = _ASCII_EMOTICON.sub("", t)
    t = _BRACKET.sub(_drop_bracket, t)
    t = _MD.sub("", t)
    t = _EMPTY_PAREN.sub("", t)             # 颜文字剥完留下的空括号
    # 剥过东西 → 收拾留下的空洞（没剥过就一字不动，守住「不改文本」的缺省语义）。
    if t != t0:
        t = _GAP_BEFORE.sub("", t)
        t = _GAP_AFTER.sub("", t)
    # 切句切在引号里留下的残片：始终处理（它也可能由切句产生，不是剥除产生的）。
    t = _ORPHAN_CLOSE.sub("", t)
    t = _ORPHAN_OPEN.sub("", t)
    t = _EDGE_PAREN_HEAD.sub("", t)
    t = _EDGE_PAREN_TAIL.sub("", t)
    t = _LEAD_PUNCT.sub("", t)
    if strip_tags:
        t = _SPACES.sub(" ", strip_emotion_tags(t))
    return t.strip() if _SPEAKABLE.search(t) else ""
