"""ark provider（一期现役）：火山 ark openai 兼容 chat/completions SSE 直连。"""
from __future__ import annotations

from .openai_chat_sse import OpenAISSEProvider


def create(cfg: dict) -> OpenAISSEProvider:
    return OpenAISSEProvider(cfg)
