"""语气决策链：一句文本 → 中立 mood（或 None = 本句不给语气）。

**铁律（来自 docs/2026-10-31-语音情绪插槽-设计稿.md §一）**：情绪不得引入任何一次额外的模型调用。
本模块只做 regex 查表 + 配置查表，**不发网络请求、不调模型**，端到端延迟增量 = 0。

## 优先级覆盖链（不加权）

```
P1  显式标签    LLM 顺手在句首/句尾吐 [playful]        ← 最可信，仅 sources.explicit_tag=true 时生效
 ↓  无则下落
P2  语境规则    笑声 / 问句 / 长句 查表                 ← sources.context
 ↓  无则下落
P3  声学感知    （本期留空，设计稿 §六）
 ↓  无则下落
P4  知秋基调    base_mood                              ← 兜底，恒有值
```

上层有值就用上层，**绝不混合**（62% 温柔 + 38% 冷面没有对应的声音；详见设计稿 §3.1）。
每层可关，关掉即整链下落一层。

## 中立 mood 的取值

建议沿用 voice-alt 的 `hormone_id` 命名：`tender / teasing / sharp / fierce / playful / deep / lazy`
—— 这是知秋自己的情绪语言，将来 `persona.inject: server` 接 Gateway 时**不用再翻译一次**。
各家术语的翻译在 config `emotion.maps.<lane>` 里，每 lane 一份（不是全局一份）。
"""
from __future__ import annotations

import re

from .clean import claim_emotion_tag

DEFAULT_MOODS = ("tender", "teasing", "sharp", "fierce", "playful", "deep", "lazy")

#: 兜底基调：任何链都没命中时用（P4）。None = 不给语气（等价于关闭情绪线）。
DEFAULT_BASE_MOOD = None


def normalize_mood(tag: str, aliases: dict | None = None) -> str | None:
    """标签/别名 → 中立 mood 名。认不出来 → None（交还给下一层，不硬猜）。"""
    t = (tag or "").strip().lower()
    if not t:
        return None
    if t in DEFAULT_MOODS:
        return t
    table = {str(k).strip().lower(): str(v).strip().lower() for k, v in (aliases or {}).items()}
    got = table.get(t)
    return got if got in DEFAULT_MOODS else None


def claim_mood(text: str, aliases: dict | None = None) -> str | None:
    """P1：从文本句首/句尾认领情绪标签 → mood（不认领的标签留给 clean 剥掉）。"""
    tag, _rest = claim_emotion_tag(text or "")
    return normalize_mood(tag, aliases) if tag else None


def match_rules(text: str, rules) -> str | None:
    """P2：按顺序跑规则表，首个命中即用。`rules = [{match: <regex>, mood: <name>}]`。

    规则表来自 config，代码不含任何硬编码业务规则 —— 换人格/换语种改配置即可。
    坏 regex / 缺字段 → 跳过该条（不炸轮，记一次警告即可）。
    """
    for rule in rules or ():
        if not isinstance(rule, dict):
            continue
        pat, mood = rule.get("match"), rule.get("mood")
        if not pat or not mood:
            continue
        try:
            if re.search(pat, text or ""):
                return str(mood).strip().lower() or None
        except re.error:
            continue
    return None


def decide_mood(text: str, cfg: dict | None = None, base: str | None = None) -> str | None:
    """走完整条链，返回中立 mood；None = 本句平念。

    cfg = tts 顶层 `emotion:` 段。cfg 为空/None → 返回 None（**不配就不生效**，
    保证老部署与改造前行为完全一致）。

    `base` = 按连接覆盖的基调（hello.overrides.mood）。**只顶掉 P4 兜底那一层**，
    P1（句尾情绪标签）/ P2（语境规则）照常优先 —— 否则「温柔基调」会把
    「哈哈」判定成平念，规则表白配了。None = 用 config 的 base_mood。
    """
    if not cfg:
        return None
    sources = cfg.get("sources") or {}
    aliases = cfg.get("aliases") or {}

    if sources.get("explicit_tag", False):          # P1
        got = claim_mood(text, aliases)
        if got:
            return got
    if sources.get("context", True):                # P2
        got = match_rules(text, cfg.get("rules"))
        if got:
            return got
    # P3 声学感知：本期留空（设计稿 §六）
    if sources.get("base", True):                   # P4
        b = base if base else cfg.get("base_mood", DEFAULT_BASE_MOOD)
        return str(b).strip().lower() if b else None
    return None
