"""当轮用户情绪提示（纯函数，一次性上下文化）。

把 ASR 模型自带的原生情绪标签 + 置信度写成一两句中文提示，作为**当轮**语气参考
交给模型自行权衡：不做映射表、不加阈值、不落盘，也不额外调模型/发请求。

不含信息 → None（= 不注入）：标签缺失、`neutral`、空串都算没信息。
"""
from __future__ import annotations

#: 提示正文（{label} / {score} 由 build 填充）。语义按 2026-11-07 决策第六节：
#: 只影响「怎么回应」，不覆盖人格与底线，不点破，不改事实/承诺。
_TEMPLATE = (
    "（当轮用户语音情绪：{label}{score}。这只是用户这一轮的状态，只作为语气参考："
    "影响你怎么回应（例如更安抚、说短一些、放慢一点），"
    "不改变你的人格与底线，不必点破，也不要因此改变事实或承诺。）"
)


def build(emotion: str | None, score: float | None = None) -> str | None:
    """→ 提示文本；无有效标签返回 None。

    标签保留模型原生英文（happy / sad / angry / surprise / fearful / disgusted），
    不归并、不发明新分类。置信度只在拿到数字时才写，缺了就整段省略。
    """
    label = emotion.strip() if isinstance(emotion, str) else ""
    if not label or label.lower() == "neutral":
        return None
    text = ""
    if isinstance(score, (int, float)) and not isinstance(score, bool):
        text = f"，置信度 {float(score):.2f}"
    return _TEMPLATE.format(label=label, score=text)
