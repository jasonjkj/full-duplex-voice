"""gateway provider（二期预留，默认 enabled: false）。

红线落点：语音服务只调 Gateway 网关的【对话面】（openai 兼容 chat/completions），
永不直连 Gateway 终端 / execute_code / 工具面；工具调用发生在 Gateway 内部，
对本服务透明。base_url 仅允许内网地址 + ${HERMES_GATEWAY_KEY} 强 key。
"""
from __future__ import annotations

from .openai_chat_sse import OpenAISSEProvider


def create(cfg: dict) -> OpenAISSEProvider:
    return OpenAISSEProvider(cfg)
