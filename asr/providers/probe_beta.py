"""测试探针 asr provider（BETA）：与 `probe_alpha` 成对，验证「听」槽切换。

说明见 `probe_alpha.py`；两者唯一差别是转写标签，用来区分结果来自哪个引擎。
生产不可达：任何发布配置的 `asr.providers` 都不登记它。
"""
from __future__ import annotations


class ProbeBetaAsrProvider:
    TAG = "PROBE-BETA"

    def __init__(self, cfg: dict):
        self._state = "ready"
        self._n = 0

    def state(self) -> str:
        return self._state

    def warmup_sync(self):
        self._state = "ready"

    def transcribe_sync(self, pcm: bytes, prompt: str | None = None) -> str:
        self._n += 1
        return f"{self.TAG}#{self._n}"


def create(cfg: dict) -> ProbeBetaAsrProvider:
    return ProbeBetaAsrProvider(cfg)
