"""energy provider 的注册入口。

实现仍在 `vad/core/energy.py`（历史文件不动，避免无谓的搬迁风险）；这里只做
「模块 → `create(entry)`」的注册适配，让 VAD 和 asr/tts 一样靠「丢一个文件」注册。
"""
from __future__ import annotations

from ..core.energy import EnergyVAD


def create(cfg: dict | None = None) -> EnergyVAD:
    return EnergyVAD(cfg)
