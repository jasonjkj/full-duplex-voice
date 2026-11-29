"""测试探针 asr provider（ALPHA）：验证「听」槽切换真的换了引擎。

为什么需要它：`faster-whisper` / `sensevoice` / `volc-plan-asr` 在本机要么缺模型文件、
要么要网络凭据，跑不出可辨识的转写结果。探针是一个**完整实现的最小 provider**，
经产品既有入口（`asr/providers/*.py`，插文件即注册）登记，走真实 `asr_for`。

转写文本带标签且逐次递增：既能在断言里区分「结果来自哪个引擎」，
又不会被会话级复读去重闸当成幻觉吞掉。

生产不可达：任何发布配置的 `asr.providers` 都不登记它。
"""
from __future__ import annotations


class ProbeAlphaAsrProvider:
    TAG = "PROBE-ALPHA"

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


def create(cfg: dict) -> ProbeAlphaAsrProvider:
    return ProbeAlphaAsrProvider(cfg)
