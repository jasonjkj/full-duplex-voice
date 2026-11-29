"""语气（情绪）能力协商：把「provider 支不支持语气」与「配置想不想要语气」拆开。

与 `common/stream_policy.py` **同构** —— 那边是「流式」这个能力维度，这边是「语气」这个能力维度。
两者共用同一套哲学，新增第三个维度时照抄这个形状，不要另造范式：

| 概念 | 谁提供 | 含义 |
|---|---|---|
| 能力 `capability` | provider 自己（`EMOTION` 声明） | 我**能不能**表达语气（客观事实） |
| 策略 `policy` | config `emotion.enabled: auto/on/off` | 我**要不要**语气（主观意图，可热切换） |
| 裁决 `resolution` | 本模块 | 两者结合后**实际传什么**，并给出人话理由 |

## 能力声明（provider 侧）

```python
EMOTION = "none"      # 明确不支持（缺省行为；写不写都行，写了表达"我确认过"）
EMOTION = "param"     # 接受 synthesize(text, emotion=<映射值>)
EMOTION = "inline"    # 读文本内联标签（如 [开心]）→ 引擎**不剥**标签
EMOTION = {"mode": "param", "values": [...], "params": [...]}
                      # 细粒度：values=允许的映射值白名单（空=不校验）
                      #         params=dict 值里允许的键白名单（未知键丢弃）
EMOTION = None        # 「说不准，看配置」→ 转问方法 emotion_capable()
```

不声明 = 完全没声明 → 转问 `emotion_capable()`，再不行按不支持处理。
**能力随配置变化**的 provider（如 fake 探针）用 `EMOTION = None` + 方法。

## 三档策略（config 侧）

| `enabled:` | 语义 | 有能力 | 没能力 |
|---|---|---|---|
| `auto`（缺省） | 有能力就用语气 | 映射后传入 | 平念（静默丢弃，只记一次 info） |
| `on` | 强制要语气 | 映射后传入 | 平念 + **告警**（`mismatch`，配置与能力不符） |
| `off` / `false` | 强制平念 | 平念 | 平念 |

## 四条红线（本模块存在的原因）

1. **每环独立裁决**。兜底链落到哪环，就按哪环的能力重新裁一次 —— 这是「不用火山 TTS 也不能坏」
   的焊点：active=火山留标签 → 失败落 edge → 重裁 → 必剥标签 + 平念。
   （与流式「能力只认 active 环」同源：能力是**当前正在用的这一环**的自有属性。）
2. **不认的 mood 一律丢弃**，绝不把中立名（如 `tender`）直传给 provider。
   各家术语不同，直传等于把上游脏字符塞进下游请求体。丢了最多平念，传错要报 400。
3. **剥标签是默认**，只有显式声明 `inline` 的 lane 才保留。方括号被念出来是最难查的事故。
4. **零额外调用、零抛异常**。本模块不 import 任何域、不发网络请求、不做 IO，可单测。

## 用法（引擎侧）

```python
r = resolve_emotion(entry, prov, mood, lane=name, emotion_cfg=cfg.get("emotion"))
body = clean_for_tts(text, strip_tags=r.strip_tags)
data = await prov.synthesize(body, emotion=r.value) if r.value is not None else ...
```
"""
from __future__ import annotations

import enum
from dataclasses import dataclass, field

from .stream_policy import Policy, parse_policy   # 同包零依赖：复用三档策略解析

__all__ = [
    "EmotionMode", "EmotionCapability", "EmotionResolution",
    "detect_emotion_capability", "describe_emotion_capability", "resolve_emotion",
]

_ABSENT = "__absent__"


class EmotionMode(enum.Enum):
    """provider 的客观语气能力（不是意图）。"""

    NONE = "none"        # 不支持（平念）
    PARAM = "param"      # 接受 emotion 形参
    INLINE = "inline"    # 读文本内联标签
    UNKNOWN = "unknown"  # 未声明（按 NONE 处理，且提示补声明）

    @property
    def supports_emotion(self) -> bool:
        return self in (EmotionMode.PARAM, EmotionMode.INLINE)


@dataclass(frozen=True)
class EmotionCapability:
    """能力 + 取值白名单 + 声明方式（health 可读）。"""

    mode: EmotionMode = EmotionMode.NONE
    values: tuple = ()          # 允许的映射值（空 = 不校验）
    params: tuple = ()          # dict 值里允许的键（空 = 不校验）
    declared_by: str = "none"   # EMOTION / emotion_capable() / none

    @property
    def supports_emotion(self) -> bool:
        return self.mode.supports_emotion

    def as_dict(self) -> dict:
        return {
            "mode": self.mode.value,
            "supports": self.supports_emotion,
            "values": list(self.values),
            "params": list(self.params),
            "declared_by": self.declared_by,
        }


def _parse_decl(raw, declared_by: str) -> EmotionCapability:
    """`EMOTION` 的四种写法 → EmotionCapability。"""
    if raw is None or raw is True or raw is False:
        # None=True 语义冲突时以「不支持」为准（安全侧）
        return EmotionCapability(EmotionMode.NONE, declared_by=declared_by)
    if isinstance(raw, dict):
        mode = str(raw.get("mode", "none")).strip().lower()
        try:
            em = EmotionMode(mode)
        except ValueError:
            em = EmotionMode.NONE
        return EmotionCapability(
            em,
            tuple(raw.get("values") or ()),
            tuple(raw.get("params") or ()),
            declared_by)
    s = str(raw).strip().lower()
    try:
        return EmotionCapability(EmotionMode(s), declared_by=declared_by)
    except ValueError:
        return EmotionCapability(EmotionMode.NONE, declared_by=declared_by)


def detect_emotion_capability(provider) -> EmotionCapability:
    """读 provider 的语气能力声明。

    顺序：类属性 `EMOTION`（值非 None 为准）→ 方法 `emotion_capable()` → NONE。
    `EMOTION = None` 与「没这个属性」同义：**去问方法**，没有方法才算不支持
    （与 `stream_policy.detect_capability` 对 None 的处理保持一致，减少认知负担）。
    """
    if provider is None:
        return EmotionCapability(EmotionMode.NONE, declared_by="none")
    raw = getattr(provider, "EMOTION", _ABSENT)
    if raw is not _ABSENT and raw is not None:
        return _parse_decl(raw, "EMOTION")
    fn = getattr(provider, "emotion_capable", None)
    if callable(fn):
        try:
            return _parse_decl(fn(), "emotion_capable()")
        except Exception:
            return EmotionCapability(EmotionMode.NONE, declared_by="emotion_capable()")
    return EmotionCapability(EmotionMode.UNKNOWN, declared_by="none")


def describe_emotion_capability(provider) -> dict:
    """health / bff 用：能力 + 声明方式（**不含任何 key**）。"""
    return detect_emotion_capability(provider).as_dict()


@dataclass
class EmotionResolution:
    """一次裁决：传什么值、剥不剥标签、为什么。"""

    value: object = None            # 映射后的情绪值（str / dict / None）
    mode: EmotionMode = EmotionMode.NONE
    strip_tags: bool = True         # True = 投喂前剥掉 [xxx] 标签（默认，安全侧）
    dropped: bool = False           # 有 mood 但没能力/没映射 → 丢弃平念
    mismatch: bool = False          # 策略 on 但 provider 没能力（配置与能力不符）
    reason: str = ""
    capability: EmotionCapability = field(default_factory=EmotionCapability)

    def as_dict(self) -> dict:
        return {
            "value": self.value if isinstance(self.value, (str, int, float, dict, list)) else None,
            "mode": self.mode.value,
            "strip_tags": self.strip_tags,
            "dropped": self.dropped,
            "mismatch": self.mismatch,
            "reason": self.reason,
        }

    def __repr__(self) -> str:
        return (f"EmotionResolution(value={self.value!r}, mode={self.mode.value}, "
                f"strip_tags={self.strip_tags}, dropped={self.dropped}, "
                f"mismatch={self.mismatch})")


def _lookup_map(emotion_cfg: dict | None, lane: str | None, ptype: str | None, mood: str):
    """`maps.<lane>` → `maps.<type>` 依次查；命中返回 (值, True)。"""
    maps = (emotion_cfg or {}).get("maps") or {}
    for key in (lane, ptype):
        if not key:
            continue
        m = maps.get(key)
        if isinstance(m, dict) and mood in m:
            return m[mood], True
    return None, False


def resolve_emotion(entry: dict | None, provider, mood: str | None = None, *,
                    lane: str | None = None, emotion_cfg: dict | None = None,
                    label: str = "provider") -> EmotionResolution:
    """裁决：**这一环**（lane/provider）拿到 mood 后实际该怎么投喂。

    entry        = 该 provider 在 config 里的条目（可写 `emotion: auto/on/off` 覆盖全局）
    provider     = 该环实例（**必须传正在用的这一环**，别拿 active 的裁决去喂兜底环）
    mood         = 中立情绪名（如 `tender`），None = 本句没有情绪输入
    lane         = provider 在 config 里的名字（查 `maps.<lane>` 用）
    emotion_cfg  = tts 顶层 `emotion:` 段（enabled / maps / base_mood...）
    """
    entry = entry or {}
    ecfg = emotion_cfg or {}
    cap = detect_emotion_capability(provider)
    ptype = getattr(provider, "type", None)

    # 策略：provider 条目里的 emotion 优先，否则用顶层 enabled（缺省 auto）
    raw_policy = entry.get("emotion", ecfg.get("enabled", None))
    policy = parse_policy(raw_policy)

    # 1) 无情绪输入 / 策略关 → 平念 + 剥标签（安全侧：宁可平念也不念方括号）
    if policy is Policy.OFF:
        return EmotionResolution(None, cap.mode, True, False, False,
                                 f"{label} 语气策略=off（配置强制平念；标签照剥）", cap)
    if not mood:
        # 兼容底线：**整条情绪线没配置**时，本模块不该产生任何新行为 —— 包括不碰文本。
        # （不配 emotion 段却把正文里的 [注1] 剥掉 = 静默改变了既有行为，不可接受。）
        # 配了但本句没情绪 → 仍剥：那时标签只可能是 LLM 吐的情绪标签，念出来是事故。
        strip = bool(ecfg) or entry.get("emotion") is not None
        why = f"{label} 本句无情绪输入 → 平念"
        if not strip:
            why += "（语气线未配置 → 文本原样，与改造前一致）"
        return EmotionResolution(None, cap.mode, strip, False, False, why, cap)

    # 2) 没能力：保住可用性（平念），但看得见
    if not cap.supports_emotion:
        hint = "（该 provider 未声明 EMOTION 能力；想支持就加 EMOTION = 'param'）"
        if cap.mode is EmotionMode.UNKNOWN:
            hint = "（未声明 EMOTION；建议显式写 EMOTION = 'none' 或 'param'）"
        if policy is Policy.ON:
            return EmotionResolution(None, cap.mode, True, True, True,
                                     f"{label} 语气策略=on 但 provider 无语气能力 → 平念{hint}", cap)
        return EmotionResolution(None, cap.mode, True, True, False,
                                 f"{label} 无语气能力 → 丢弃 mood={mood} 平念{hint}", cap)

    # 3) 有能力 → 按本 lane 的映射表翻译（查不到 = 丢弃，绝不直传中立名）
    value, found = _lookup_map(ecfg, lane, ptype, mood)
    if not found:
        where = f"maps.{lane or ptype}"
        return EmotionResolution(None, cap.mode, True, True, policy is Policy.ON,
                                 f"{label} mood={mood} 在 {where} 无映射 → 丢弃平念"
                                 f"（补一行 {where}.{mood} 即可生效）", cap)

    # 4) 白名单校验：dict 值按键过滤，标量值按 values 过滤，不合就丢
    if cap.params and not isinstance(value, dict):
        # 声明了「我收 rate/pitch 这类键」却给了标量 —— 配置写错了，且 provider 会静默忽略
        return EmotionResolution(None, cap.mode, True, True, policy is Policy.ON,
                                 f"{label} mood={mood} 的映射值是 {type(value).__name__}，"
                                 f"但该 provider 只收 dict（键限于 {list(cap.params)}）→ 丢弃平念", cap)
    if isinstance(value, dict) and cap.params:
        value = {k: v for k, v in value.items() if k in cap.params}
        if not value:
            return EmotionResolution(None, cap.mode, True, True, policy is Policy.ON,
                                     f"{label} mood={mood} 的映射键全不在 {list(cap.params)} → 丢弃平念", cap)
    elif isinstance(value, str) and cap.values and value not in cap.values:
        return EmotionResolution(None, cap.mode, True, True, policy is Policy.ON,
                                 f"{label} mood={mood} 映射为 {value!r}，不在该 provider 声明的"
                                 f" values 白名单 → 丢弃平念", cap)

    strip = cap.mode is not EmotionMode.INLINE
    why = f"{label} mood={mood} → {value!r}（{cap.mode.value}）"
    if not strip:
        why += "；inline 能力 → 保留文本内联标签"
    return EmotionResolution(value, cap.mode, strip, False, False, why, cap)
