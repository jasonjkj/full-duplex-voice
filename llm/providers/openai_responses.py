"""openai_responses provider：POST /v1/responses，服务端持上下文（conversation）。

传输骨架见 `llm/core/sse_transport.py`；这里只保留 body 构造与 delta 解析。
"""
from __future__ import annotations

import json
from typing import AsyncIterator

import aiohttp

from ..core.errors import LlmError
from ..core.sse_transport import post_sse, require_endpoint


class OpenAIResponsesProvider:
    STATE = "server"
    TOOLS = True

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

    async def stream_responses(self, text_or_messages, conversation_id: str | None,
                               utt: str | None = None,
                               turn_note: str | None = None) -> AsyncIterator[str]:
        cfg = self.cfg
        api_key, base_url = require_endpoint(cfg)
        inp = text_or_messages
        if isinstance(inp, list):
            inp = [{"role": m.get("role"), "content": m.get("content")}
                   for m in inp if m.get("role") in ("user", "assistant")]
        body = {
            "model": cfg.get("model", ""),
            "input": inp,
            "stream": True,
            # 只在“确实带了 conversation”时才让服务端落链：fail-open 重投没有链，
            # 不能再顺手在服务端新建一条（否则失败轮也会留下脏链）。
            "store": bool(conversation_id),
        }
        if conversation_id:
            body["conversation"] = conversation_id
        # `instructions` 是**请求级**附加说明（不进 conversation），当轮临时提示拼在末尾：
        # 只影响这一次请求，服务端历史里不留痕。
        instructions = str(cfg.get("instructions") or "").strip()
        note = (turn_note or "").strip()
        if note:
            instructions = f"{instructions}\n\n{note}" if instructions else note
        if instructions:
            body["instructions"] = instructions
        if "temperature" in cfg:
            body["temperature"] = float(cfg["temperature"])
        # timeout 默认 90 由本 provider 保留：与 chat 的 60 是刻意差异，不在此统一
        timeout_s = float(cfg.get("timeout_s", 90))
        session = await self._get_session()
        # 逐句 ID 透传（仅为上游日志对账；服务端不据此做幂等/去重）
        extra = {"X-Utt-Id": utt} if utt else None
        async for piece in post_sse(session, base_url, body, api_key, timeout_s,
                                    self._extract_delta, extra_headers=extra):
            yield piece

    @staticmethod
    def _extract_delta(data: str) -> str:
        try:
            obj = json.loads(data)
        except Exception:
            return ""
        if obj.get("type") == "response.output_text.delta":
            return obj.get("delta") or ""
        return ""


def create(cfg: dict) -> OpenAIResponsesProvider:
    return OpenAIResponsesProvider(cfg)
