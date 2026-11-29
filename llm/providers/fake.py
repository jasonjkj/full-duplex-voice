"""fake llm provider（e2e/单测专用）：脚本化 delta，无网络。"""
from __future__ import annotations

import asyncio
from typing import AsyncIterator


class FakeLlmProvider:
    def __init__(self, cfg: dict):
        self.reply = (cfg or {}).get("reply", "收到，这是测试回复。")
        self.model = "fake"

    async def stream(self, messages: list[dict], **kw) -> AsyncIterator[str]:
        for piece in self.reply:
            yield piece
            await asyncio.sleep(0)  # 让出事件循环，模拟流式

    async def close(self):
        pass


def create(cfg: dict) -> FakeLlmProvider:
    return FakeLlmProvider(cfg)
