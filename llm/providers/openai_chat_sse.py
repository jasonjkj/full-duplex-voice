"""openai_chat_sse provider 基座：POST chat/completions + SSE 流式 delta。

只吐文本 delta，不暴露 SSE 细节（spec §2.5 接口契约）。
传输骨架见 `llm/core/sse_transport.py`；这里只保留 body 构造与 delta 解析。
"""
from __future__ import annotations

import json
from typing import AsyncIterator

import aiohttp

from ..core.errors import LlmError
from ..core.sse_transport import post_sse, require_endpoint


class OpenAISSEProvider:
    STATE = "stateless"
    TOOLS = False

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.model = cfg.get("model", "")
        self._session: aiohttp.ClientSession | None = None

    async def _get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    async def close(self):
        if self._session and not self._session.closed:
            await self._session.close()

    async def stream(self, messages: list[dict], **kw) -> AsyncIterator[str]:
        cfg = self.cfg
        api_key, base_url = require_endpoint(cfg)
        payload = {
            "model": kw.get("model") or self.model,
            "messages": messages,
            "stream": True,
            "temperature": float(cfg.get("temperature", 0.6)),
        }
        # 思考开关（火山方舟 thinking 协议）：disabled=关思考，语音场景省掉思考期首字延迟
        thinking = cfg.get("thinking")
        if thinking:
            payload["thinking"] = {"type": thinking} if isinstance(thinking, str) else thinking
        # timeout 默认 60 由本 provider 保留：chat 与 responses 的默认值不同，不在此统一
        timeout_s = float(cfg.get("timeout_s", 60))
        session = await self._get_session()
        # 逐句 ID 透传（仅为上游日志对账；不参与请求体/上下文裁决）
        utt = kw.get("utt")
        extra = {"X-Utt-Id": utt} if utt else None
        async for piece in post_sse(session, base_url, payload, api_key, timeout_s,
                                    self._extract_delta, extra_headers=extra):
            yield piece

    @staticmethod
    def _extract_delta(data: str) -> str:
        try:
            obj = json.loads(data)
        except Exception:
            return ""
        delta = (obj.get("choices") or [{}])[0].get("delta") or {}
        return delta.get("content") or ""


def create(cfg: dict) -> OpenAISSEProvider:
    return OpenAISSEProvider(cfg)
