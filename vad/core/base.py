"""Vad 协议与共享常量。"""
from __future__ import annotations

from typing import Protocol

import numpy as np

Event = str  # "idle" | "start" | "speech" | "end"


class Vad(Protocol):
    def push(self, frame: np.ndarray, barge_guard: bool = False) -> tuple[Event, np.ndarray | None]: ...
    def flush(self) -> np.ndarray | None: ...
    def reset(self) -> None: ...
