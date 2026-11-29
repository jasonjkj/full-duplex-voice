"""LLM provider 共用 SSE 传输骨架。

只收敛「鉴权校验 → headers → timeout → POST → 状态码 → SseParser 循环 → 3 类异常映射」。
payload 构造与 delta 解析仍归各 provider：两家协议（chat/completions 与 responses）不同，
统一它们会抹平协议差异。

放在 `core/` 的理由：
- 依赖 [LlmError] 与 [SseParser]，是 LLM 域私有语义，不该下沉到跨域 `common/`；
- 放进 `providers/` 会被「插文件即 type」的注册面误当成 provider。
"""
from __future__ import annotations

from typing import AsyncIterator, Callable

import aiohttp

from .errors import ContextOverflowError, LlmError
from .sse import SseParser

# 超限类的判定：状态码 + body 关键词。只对「这类状态码」看 body，
# 不对整条错误串做子串匹配（否则 request id / 其它数字里的 400 也会误命中）。
_OVERFLOW_STATUS = (400, 413, 422)
_OVERFLOW_MARKERS = (
    "context length",
    "context_length_exceeded",
    "maximum context",
    "max message tokens",
    "too many tokens",
    "prompt is too long",
    "input is too long",
)


def _is_context_overflow(status: int, body: str) -> bool:
    if status not in _OVERFLOW_STATUS:
        return False
    low = body.lower()
    return any(marker in low for marker in _OVERFLOW_MARKERS)


def require_endpoint(cfg: dict) -> tuple[str, str]:
    """校验并返回 (api_key, base_url)，报错文案与抽取前逐字一致。"""
    api_key = cfg.get("api_key") or ""
    if not api_key:
        raise LlmError("llm provider 缺 api_key（检查 ${ENV} 是否注入）")
    base_url = cfg.get("base_url")
    if not base_url:
        raise LlmError("llm provider 缺 base_url（检查配置是否注入）")
    return api_key, base_url


def auth_headers(api_key: str, extra: dict[str, str] | None = None) -> dict[str, str]:
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "User-Agent": "doubao-voice/1.0",
    }
    if extra:
        headers.update(extra)
    return headers


async def post_sse(
    session: aiohttp.ClientSession,
    url: str,
    payload: dict,
    api_key: str,
    timeout_s: float,
    extract_delta: Callable[[str], str],
    extra_headers: dict[str, str] | None = None,
) -> AsyncIterator[str]:
    """POST 并逐条吐文本 delta；异常类型、文案与抽取前一致。

    [timeout_s] 由调用方传入（chat 默认 60、responses 默认 90），不在此处统一默认值。
    """
    timeout = aiohttp.ClientTimeout(total=timeout_s)
    try:
        async with session.post(url, json=payload,
                                headers=auth_headers(api_key, extra_headers),
                                timeout=timeout) as r:
            if r.status != 200:
                full = await r.text()
                body = full[:300]
                err_type = (ContextOverflowError
                            if _is_context_overflow(r.status, full) else LlmError)
                raise err_type(f"LLM 上游 {r.status}: {body}", status=r.status)
            parser = SseParser()
            async for raw in r.content.iter_any():
                for data in parser.feed(raw.decode("utf-8", errors="ignore")):
                    piece = extract_delta(data)
                    if piece:
                        yield piece
                if parser.finished:
                    break
            for data in parser.flush():
                piece = extract_delta(data)
                if piece:
                    yield piece
    except TimeoutError as e:
        raise LlmError(f"LLM 请求超时（{timeout.total}s）") from e
    except aiohttp.ClientError as e:
        # DNS / 连接拒绝 / TLS / 非法 URL 等统一收口到域私有异常
        raise LlmError(f"LLM 请求失败: {type(e).__name__}: {e}") from e
    except OSError as e:
        raise LlmError(f"LLM 网络错误: {type(e).__name__}: {e}") from e
