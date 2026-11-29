"""TTS 合成流水线：按句保序下发，lookahead 预取（播第 N 句时合成第 N+1 句）。

把 TTS 延迟藏进播放时长；单句全链失败 → 该句 data=None（session 跳过不炸轮）。
取消语义：调用方 cancel 本协程即可，挂起的预取任务一并取消。

**产出格式 mime 跟着数据走**（2026-10-31 加）：一句的音频可能来自链上任意一环，
而各环格式可以不同（active 出 pcm、兜底环出 mp3）。播放器必须按**实际产出环**
的格式解，按 active 环的声明去解兜底环的音频会解出一串噪音。
所以 mime 从 provider 声明 → engine → 这里 → session，一路跟数据一起走。
"""
from __future__ import annotations

import asyncio
from typing import AsyncIterable, AsyncIterator

from .engine import FALLBACK_MIME


def _ex_kws(base_mood: str | None, base_speaker: str | None = None,
            base_section: str | None = None) -> dict:
    """给带格式接口凑关键字：**没覆盖就不传**（老 stub 不吃这些，不能硬塞）。"""
    kws: dict = {}
    if base_mood is not None:
        kws["base_mood"] = base_mood
    if base_speaker is not None:
        kws["base_speaker"] = base_speaker
    if base_section is not None:
        kws["base_section"] = base_section
    return kws


async def _iter_pieces(engine, text: str,
                       base_mood: str | None = None,
                       base_speaker: str | None = None,
                       base_section: str | None = None) -> AsyncIterator[tuple[bytes, str]]:
    """一句 → 逐分片 `(chunk, mime)`。

    优先走带格式的 `stream_sentence_ex()`；老 engine（单测 stub）只有老签名 →
    退化成老产出 + 缺省格式（框架承诺 4：无能力不崩，下游代码不分叉）。
    """
    if hasattr(engine, "stream_sentence_ex"):
        async for chunk, mime in engine.stream_sentence_ex(
                text, **_ex_kws(base_mood, base_speaker, base_section)):
            yield chunk, mime
    else:
        async for chunk in engine.stream_sentence(text):
            yield chunk, FALLBACK_MIME


async def _synth_one(engine, text: str,
                     base_mood: str | None = None,
                     base_speaker: str | None = None,
                     base_section: str | None = None) -> tuple[bytes | None, str]:
    """整句合成 → `(data, mime)`，同样兼容只有老签名的 engine。"""
    if hasattr(engine, "synthesize_ex"):
        return await engine.synthesize_ex(
            text, **_ex_kws(base_mood, base_speaker, base_section))
    return await engine.synthesize(text), FALLBACK_MIME


async def _stream_chunks(engine, i: int, text: str, base_mood: str | None = None,
                         base_speaker: str | None = None,
                         base_section: str | None = None):
    """一句 → 逐分片 (i, chunk, last, mime)。

    缓冲一片再发：只有拿到下一片才知道当前片不是最后一片；代价是一片间隔（~70ms）。
    """
    buf: tuple[bytes, str] | None = None
    async for chunk, mime in _iter_pieces(engine, text, base_mood, base_speaker,
                                          base_section):
        if buf is not None:
            yield i, buf[0], False, buf[1]
        buf = (chunk, mime)
    if buf is not None:
        yield i, buf[0], True, buf[1]


async def stream_synth(engine, sentences: AsyncIterable[tuple[int, str]],
                       lookahead: int = 1,
                       base_mood: str | None = None,
                       base_speaker: str | None = None,
                       base_section: str | None = None
                       ) -> AsyncIterator[tuple[int, bytes | None, bool, str]]:
    """sentences: (句号 i, 文本) 有序流；产出 `(i, data|None, last, mime)` 保序。

    流式能力可选：有流式环就逐分片下发（边合成边发），否则整句产出（last 恒 True）。
    契约对下游一致 —— 下游不需要知道自己走的是哪条路，只看 mime 决定怎么解。
    `base_speaker` = 按连接覆盖的音色（只有声明了 SPEAKER 能力的环会吃）。
    `base_section` = 本轮跨句段落 id（同一轮的句子共用，只有声明 SECTION 的环会吃）。
    """
    if getattr(engine, "can_stream", None) and engine.can_stream():
        # 流式：串行按句边收边发（concurrency=1 的纪律，预取对边收边发无意义）
        async for i, text in sentences:
            async for item in _stream_chunks(engine, i, text, base_mood, base_speaker,
                                             base_section):
                yield item
        return

    pending: dict[int, asyncio.Task] = {}

    async def synth(i: int, text: str):
        return i, await _synth_one(engine, text, base_mood, base_speaker, base_section)

    try:
        it = sentences.__aiter__()
        exhausted = False
        next_emit: list[tuple[int, str]] = []  # 小窗口缓冲（保序发射）
        while True:
            while not exhausted and len(pending) <= lookahead:
                try:
                    i, text = await it.__anext__()
                except StopAsyncIteration:
                    exhausted = True
                    break
                pending[i] = asyncio.create_task(synth(i, text))
                next_emit.append((i, text))
            if not next_emit:
                break
            i, _ = next_emit.pop(0)
            _, (data, mime) = await pending.pop(i)
            yield i, data, True, mime
    finally:
        for t in pending.values():
            t.cancel()
        if pending:
            # 排空被取消的 task，避免 asyncio「Task was destroyed but it is pending」悬挂
            await asyncio.gather(*pending.values(), return_exceptions=True)
