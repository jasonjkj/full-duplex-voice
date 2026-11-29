"""VAD 参数解析：**全仓唯一入口**（entry → config 段 → 内置兜底）。

背景：energy VAD 曾同时存在两套默认值（`energy.DEFAULTS` 与 `config.yaml`），
改一处就会「自检一套、线上另一套」。这里收敛成单源：
优先级**显式写在 `resolve_params()` 函数体内**，自检与线上装配只走这一个函数。

用法：
    resolved = resolve_params(entry, section)   # entry 最高，section 次之，FALLBACKS 兜底
    resolved.values                             # 可直接喂给实现
    resolved.lines()                            # ["frame_ms=20 [fallback]", ...]
    resolved.warning()                          # 有键落到兜底时的一条汇总（否则 None）
"""
from __future__ import annotations

from dataclasses import dataclass

#: 代码内兜底：**只保留「config 缺该键时必须有个值」的键**。
#: 值与改造前 `energy.DEFAULTS` 逐项一致——改动会改变「无任何 vad 配置」时的行为，
#: 因此除「删掉实现从未读取的冗余键」外不得再动。
#: （已删除 `barge_guard`：它只是配置里的死键，`EnergyVAD` 从未读取，`push()` 的
#:  guard 档位由会话按轮次传入。）
FALLBACKS = {
    "frame_ms": 20,
    "preroll_ms": 300,
    "min_speech_ms": 60,
    "guard_min_speech_ms": 500,   # AI 说话期起判确认窗：持续有声 0.5s 才认（防噪声掐死轮次）
    "silence_ms": 600,
    # 判停双窗口（二期-3）：仅「注入语义判据 + mode=off」时生效；guard 档仍走 silence_ms。
    "endpoint_min_ms": 500,       # 下限：静音满这么久才问「说完没」
    "endpoint_max_ms": 3000,      # 上限：一直没信号就兜底收句（业界 LiveKit 同值）
    "max_utterance_s": 12,
    "thr_idle": 0.007,
    "thr_barge_guard": 0.010,
}
_SCALAR_KEYS = tuple(FALLBACKS)
_EMA_FALLBACKS = {"up": 0.02, "down": 0.98, "cap": 0.05}

SOURCE_ENTRY = "entry"
SOURCE_CONFIG = "config"
SOURCE_FALLBACK = "fallback"


@dataclass(frozen=True)
class Resolved:
    """解析结果：生效值 + 逐键出处。"""

    values: dict
    sources: dict  # key（含 `noise_ema.up` 这类子键）→ entry|config|fallback

    def fallback_keys(self) -> list[str]:
        return [k for k, s in self.sources.items() if s == SOURCE_FALLBACK]

    def lines(self) -> list[str]:
        """逐项 `参数=值 [出处]`，自检/调试打印用。"""
        out = [f"{k}={self.values[k]} [{self.sources[k]}]" for k in _SCALAR_KEYS]
        out += [f"noise_ema.{sub}={self.values['noise_ema'][sub]} "
                f"[{self.sources['noise_ema.' + sub]}]" for sub in _EMA_FALLBACKS]
        return out

    def warning(self) -> str | None:
        """有键落到兜底时返回**一条**汇总（逐键刷屏留给 `lines()`）。"""
        fb = self.fallback_keys()
        if not fb:
            return None
        pairs = ", ".join(f"{k}={_value_of(self, k)}" for k in fb)
        return (f"以下参数未配置，使用内置兜底：{pairs}"
                f"（想固定取值请写进 config.yaml 的 vad.providers.energy）")


def _value_of(resolved: Resolved, key: str):
    if key.startswith("noise_ema."):
        return resolved.values["noise_ema"][key.split(".", 1)[1]]
    return resolved.values[key]


def resolve_params(entry: dict | None = None,
                   section: dict | None = None) -> Resolved:
    """解析 energy VAD 参数。**优先级就写在下面**，别处不许再写默认值。

    ① `entry`   —— 调用方显式传入的覆盖（会话级/测试用），最高
    ② `section` —— config.yaml 对应段（`vad.providers.energy` 或 `vad` 顶层同名键）
    ③ `FALLBACKS` —— 仅当 ①② 都没有这个键时才用
    """
    entry = entry or {}
    section = section or {}
    values: dict = {}
    sources: dict[str, str] = {}

    for key in _SCALAR_KEYS:
        if key in entry:            # ① 显式 entry
            values[key], sources[key] = entry[key], SOURCE_ENTRY
        elif key in section:        # ② config 段
            values[key], sources[key] = section[key], SOURCE_CONFIG
        else:                       # ③ 代码兜底（仅缺键时）
            values[key], sources[key] = FALLBACKS[key], SOURCE_FALLBACK

    # noise_ema 是子键段：逐子键按同一优先级解析（config 只写一部分也成立）
    ema_entry = entry.get("noise_ema") or {}
    ema_section = section.get("noise_ema") or {}
    ema: dict = {}
    for sub, default in _EMA_FALLBACKS.items():
        if sub in ema_entry:
            ema[sub], sources[f"noise_ema.{sub}"] = ema_entry[sub], SOURCE_ENTRY
        elif sub in ema_section:
            ema[sub], sources[f"noise_ema.{sub}"] = ema_section[sub], SOURCE_CONFIG
        else:
            ema[sub], sources[f"noise_ema.{sub}"] = default, SOURCE_FALLBACK
    values["noise_ema"] = ema

    return Resolved(values=values, sources=sources)
