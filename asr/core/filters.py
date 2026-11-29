"""幻觉过滤链（纯函数，配置驱动；spec §6.3 中的置信度/时长/字数/去重闸）。

统一语义：返回 "" = 无效句，session 回 listening 不进 LLM。
"""
from __future__ import annotations

import re
from enum import Enum

_PUNCT = "。，,.!！?？；;：:、…—~～· \t\r\n"


class TextSource(str, Enum):
    """文本来源 —— 决定走哪套闸，是所有文本闸调用点必填的「类型级」前提。

    - `ASR`：语音识别输出。置信度 / 字数 / 复读去重闸都只为它存在。
    - `TYPED`：键盘输入（人明确打的）。只做基本清洗，**绝不**过上述 ASR 闸：
      「复读」在打字场景是用户没等到回复又发一次（2026-11-05 实测会被静默吞成空轮）。
    """

    ASR = "asr"
    TYPED = "typed"


from common.runlog import log as _log  # 统一落点：控制台 + .local/logs/voice.log


def min_chars_ok(text: str, min_chars: int) -> bool:
    return len(text.strip(_PUNCT)) >= min_chars


def apply_filters(text: str, *, audio_s: float, min_audio_s: float,
                  min_chars: int,
                  last_text: str | None,
                  logprob: float | None = None,
                  min_logprob: float | None = None) -> str:
    """各路闸（时长/置信度/字数/去重）过后的净文本；被滤 → ""。"""
    if audio_s < min_audio_s:
        return ""
    text = (text or "").strip()
    if not text:
        return ""
    # 置信度闸：provider 给了置信度且配置开启时才生效（低分幻觉直接丢）
    if logprob is not None and min_logprob is not None and logprob < min_logprob:
        _log(f"[asr] 置信度闸丢弃 conf={logprob:.2f} < {min_logprob}: {text[:30]!r}")
        return ""
    if not min_chars_ok(text, min_chars):
        return ""
    text = re.sub(r"\s+", "", text)
    if last_text is not None and text == last_text:
        return ""
    return text
