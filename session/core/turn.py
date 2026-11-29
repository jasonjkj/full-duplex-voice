"""一轮对话编排：ASR → LLM 分句 → TTS 流水线（lookahead 预取）→ 下行二进制帧。

gen 世代比对落点：ASR 返回后 / LLM 每个 delta / TTS 每句合成后 / 下发前。
被取消 = 自然作废（线程/流不可强杀，结果落地即弃）；半截回复一期不入历史。
"""
from __future__ import annotations

import asyncio
import contextlib

from asr.bff import AsrNotReady, TextSource  # 类型引用经 bff 门面（装配仍走 wiring 注入实例）
from common.text_break import soft_break_zh  # 展示层折行（纯函数；TTS 分句/历史不经过它）
from llm.bff import ContextOverflowError, emotion_note  # 超限判据 + 当轮情绪提示（经 bff 门面）

from . import state as st
from .log import _log  # 日志实现移入同域叶子（2026-11-06）：barge.py 也要用，不能再挂在 turn 上
from .media_tags import MediaTagStream, kind_of, load_image_or_video
from .trace import TurnTrace


def _meta_str(meta: dict | None, key: str) -> str | None:
    """从 ASR 元信息里取字符串标签；缺失 / 空 / 非字符串一律 None（拿不到就置空）。"""
    if not isinstance(meta, dict):
        return None
    value = meta.get(key)
    return value if isinstance(value, str) and value else None


def _meta_score(meta: dict | None, key: str) -> float | None:
    """从 ASR 元信息里取数值分数；缺失 / 非数字（含 bool）一律 None，不猜。"""
    if not isinstance(meta, dict):
        return None
    value = meta.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


class TurnRunner:
    def __init__(self, session):
        self.s = session  # Session（持 services/gen/seq/history/ws）

    async def run(self, pcm: bytes, gen: int, text: str | None = None,
                  meta: dict | None = None):
        """语音轮。text 非空 = 边说边识别已拿到文本（跳过整句 ASR，但**仍过** ASR 幻觉闸）。

        text 非空时 `meta` 由流式收尾带进来（情绪等旁路标签）；走整句 ASR 时忽略入参、
        以 `transcribe_with_meta` 的返回为准。
        """
        s = self.s
        trace = TurnTrace()          # t0 ≈ 用户说完（整句路径 ASR 在 t0 之后）
        try:
            if text is None:
                # P1 受控上下文偏置：最近几轮真实对话 → initial_prompt，压专名错识别
                prompt = s.asr.build_bias_prompt(s.history) \
                    if hasattr(s.asr, "build_bias_prompt") else None
                if hasattr(s.asr, "transcribe_with_meta"):
                    text, meta = await s.asr.transcribe_with_meta(
                        pcm, last_text=s.last_transcript, prompt=prompt)
                else:  # 无该能力的老引擎：行为与之前完全一致（meta 保持 None）
                    text = await s.asr.transcribe(pcm, last_text=s.last_transcript,
                                                  prompt=prompt)
            else:
                text = s.asr.filter_text(text, source=TextSource.ASR,
                                         last_text=s.last_transcript)
        except AsrNotReady:
            stt = s.asr.state()
            if s._asr_warn_state != stt:
                s._asr_warn_state = stt
                _log(f"[session] asr 未就绪（{stt}），本轮语音被丢弃")
            # 先回 listening 再报 warming：客户端状态机回位，最后一条是「加载中」提示
            await s.send_state(st.LISTENING)
            await s.send_json({
                "type": "session.warming", "component": "asr", "state": stt,
                "eta_ms": int(getattr(getattr(s.asr, "provider", None),
                                      "WARM_ETA_MS", 3000))})
            return
        s._asr_warn_state = None          # 识别成功 → 下次再未就绪时重新留痕
        trace.mark("asr")                 # 文本定稿（流式识别收尾也落在这里）
        await self._run_turn(text, gen, from_asr=True, meta=meta, trace=trace)

    async def run_typed(self, text: str, gen: int):
        """打字轮：与语音共用同一条下游流水线，但**不得**过 ASR 幻觉闸。

        复读去重 / blocklist / 置信度 / 字数闸都是给识别输出用的；打字是人明确输入，
        这里只去首尾空白（非空与长度上限在 `Session.on_ctl` 入口校验）。
        """
        text = self.s.asr.filter_text(text, source=TextSource.TYPED)
        await self._run_turn(text, gen, from_asr=False, trace=TurnTrace())

    async def _run_turn(self, text: str, gen: int, *, from_asr: bool,
                        meta: dict | None = None, trace: TurnTrace | None = None):
        """从「已定文本」往后的公共流水线：状态机 → 历史 → LLM → TTS → 下行。

        `from_asr` 只决定是否推进 `last_transcript`：复读去重基准只跟随识别输出，
        打字不污染它（否则用户打完字再用嘴说同一句，会被 ASR 闸静默吞掉）。
        `meta` 是 ASR 模型自带的情绪/音频事件：情绪仅作为**当轮**临时提示交给 LLM
        （不写历史、不落盘、不加阈值），事件只落会话记录；没有就是 None（打字轮恒为 None）。
        """
        s = self.s
        svc = s.services
        trace = trace or TurnTrace()   # 直接调用的老路径也要有打点，不报错
        utt = None  # 定稿后才发号；异常早退路径可能还没号
        # 每轮先复位：上一轮的标签不得残留到本轮（拿不到 = 空）。
        s.user_emotion = _meta_str(meta, "emotion")
        s.user_audio_event = _meta_str(meta, "event")
        # 当轮语气提示：无标签 / neutral / 任何异常 → None（静默跳过，绝不影响本轮回复）。
        try:
            turn_note = emotion_note(s.user_emotion, _meta_score(meta, "emotion_score"))
        except Exception:
            turn_note = None
        try:
            s.ai_recent_sentences.clear()
            s.said_sentences.clear()
            await s.send_state(st.TRANSCRIBING)
            if gen != s.gen:
                return
            if not text:  # 空转写（幻觉/无效句）→ 回 listening，不进 LLM
                await s.send_state(st.LISTENING)
                return
            # 逐句 ID：从「用户话定稿」起贯穿状态帧 / 字幕 / LLM 请求头 / done。
            # 只做可观测，不做去重；同一句被重复投递时会在上游日志里看到同一个 utt。
            utt = s.next_utt()
            # emotion/event 标签只做记录与提示：模型没给就是 None，不参与判定/时序。
            _log(f"[session] utt={utt} gen={gen} src={'asr' if from_asr else 'typed'} "
                 f"chars={len(text)} emotion={s.user_emotion} "
                 f"event={s.user_audio_event}")
            if from_asr:
                s.last_transcript = text  # 会话级去重闸的下轮基准
            await s.send_json({"type": "input.transcript", "text": text, "final": True,
                               "utt": utt})
            s.history.append({"role": "user", "content": text})
            s.trim_history()
            await s.send_state(st.THINKING, utt=utt)

            # 大脑用**本会话**的引擎（overrides.llm 可能指定了别的档位），不是全局那个。
            llm = s.llm_engine
            splitter = llm.make_splitter(s.sentence_cfg)
            texts: dict[int, str] = {}
            q: asyncio.Queue = asyncio.Queue()
            media_paths: list[str] = []
            asides: list[str] = []
            # 读侧快照：LLM 流式期间本会话还会 append/trim 历史（轮末落回复、下一轮抢占），
            # 传本体等于把一个正在被改的 list 交给下游遍历。拷一份，读侧看到一致视图。
            llm_failed = {"v": False}  # LLM 中途抛错 → 半截回答不落 assistant 历史
            # 上一轮被打断 → 本轮补一条一次性「作废」提示（请求级 instructions：
            # 不进 conversation、不落历史）；用完即清，只影响紧接的这一轮。
            abandon = s._abandon_note
            if abandon:
                s._abandon_note = None
                turn_note = f"{turn_note}\n\n{abandon}" if turn_note else abandon
                _log(f"[session] turn_note+=abandon utt={utt}")
            prod = asyncio.create_task(
                self._llm_sentences(gen, llm, text, [dict(m) for m in s.history], s.id,
                                    splitter, texts, q, media_paths, asides, llm_failed,
                                    utt=utt, turn_note=turn_note, trace=trace))
            try:
                first = True
                # 早退（打断 / 异常）也必须显式关掉合成器，别把 in-flight 合成协程丢给 GC
                async with contextlib.aclosing(
                        svc.tts_stream(s.tts, self._sentence_iter(q), svc.tts_lookahead,
                                       base_mood=s.base_mood,
                                       base_speaker=s.base_speaker,
                                       base_section=utt)) as tts_gen:
                    async for i, data, last, mime in tts_gen:
                        if gen != s.gen:
                            return
                        # 流式下同一句会来多个分片：文本只累加一次（否则回声判定基准被重复灌）
                        new_sentence = i not in s.said_sentences
                        if new_sentence:
                            s.said_sentences.add(i)
                            # 回声基准只算用户可能真的听到的句子；data=None
                            # （整句全链失败）一个字节都没发出去，不纳入。
                            if data is not None:
                                s._note_ai_sentence(texts.get(i, ""))
                        if data is None:
                            continue  # 单句全链失败 → 跳过不炸轮
                        trace.mark("tts")     # 首个音频分片产出（TTS 链路，含转码）
                        if first:
                            first = False
                            s.speaking = True
                            trace.mark("play")   # 首帧下行发出
                            # 出声起点：客户端日志里的「首声」与这条按 utt 对账
                            # （「怎么说半天没声音」= 有 thinking 没这条，卡在 LLM/TTS）。
                            _log(f"[session] 出声开始 utt={utt} gen={gen} seq={s.seq}")
                            await s.send_state(st.SPEAKING, utt=utt)
                        if new_sentence:
                            # 逐句字幕：本句第一帧下发的同一时刻给出句序与原文，
                            # 客户端据此高亮「正在念哪一句」，不用自己再切一遍句。
                            await s.send_json({"type": "response.audio.sentence", "gen": gen, "i": i,
                                               "text": texts.get(i, "")})
                        s.seq += 1
                        await s.send_audio(gen, i, data, last=last, mime=mime)
                        if last:
                            # I3 截断记账：这一句的音频已**完整下发**，打断时要写进历史。
                            # 只认 last 帧，正在合成的半句不记。
                            s._note_spoken(texts.get(i, ""))
                await prod
            finally:
                if not prod.done():
                    prod.cancel()
                    try:
                        await prod
                    except (asyncio.CancelledError, Exception):
                        pass
            if gen != s.gen:
                return  # 被打断：半截回复不入历史（一期语义）
            # 正文与「TTS 是否产出」解耦：流式分支清洗后为空会零产出（不 yield 任何帧），
            # 若按产出累加就会丢句。这里按入队顺序 join 完整 texts，done/历史都以它为准。
            full = "".join(texts[i] for i in sorted(texts)).strip()
            if asides:
                note = "".join(asides)
                full = f"{full}{note}" if full else note
            # 历史留 MEDIA: 行，下一轮模型知道自己发过哪张图（和微信网关同一条标签）。
            # 下发给客户端的 done 正文不含路径。
            stored = full
            if media_paths:
                tags = "\n".join(f"MEDIA:{p}" for p in media_paths)
                stored = f"{full}\n{tags}".strip() if full else tags
            if stored and not llm_failed["v"]:
                s.history.append({"role": "assistant", "content": stored})
                s.trim_history()
            # 本轮已整句入史 → 截断记账的基准作废，避免打断时重复追加同一段。
            s._spoken = []
            # text 仍是原文（历史/上下文契约不变）；display_text 只给客户端排版，
            # 让长回答在屏幕上按句/段折行，不再糊成一整段（客户端无能力位时忽略即可）。
            await s.send_json({"type": "response.text.done", "text": full, "gen": gen, "seq": s.seq,
                               "utt": utt, "display_text": soft_break_zh(full)})
            # 音频下发完 ≠ 播放完：浏览器还有排队未播的音频。
            # 出声期状态必须覆盖「实际还在响」的整段时间，否则用户说「打断」
            # 时服务端已判非出声期 → 关键词打断失效（v1.5 实测坑）。
            # 顺序（P2-7）：先 arm（pending=True）再发 turn_final —— 客户端零延迟回报
            # playback_done 时 pending 已就绪，不会被拒后卡到 cap 超时。
            await s.finish_turn_audio(gen, had_audio=not first)
            if not first:
                # 权威出声期定界（P1 根治，2026-11-02）：**整轮**音频流已下发完毕。
                # 发 turn_final 让客户端知道「不会再来了」，此时才允许队列排空回报
                # playback_done —— 否则 lookahead 句间空档会被当成播完，提前打断在途 turn。
                await s.notify_turn_final(gen)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            _log(f"[session] turn 异常 utt={utt}: {type(e).__name__}: {e}")
            s.speaking = False
            payload = {"type": "error", "code": "turn",
                       "text": f"{type(e).__name__}: {e}", "fatal": False}
            if utt:
                payload["utt"] = utt
            await s.send_json(payload)
            # 必须回 listening：否则客户端卡在 thinking，提示音永久滴答（实测坑）
            await s.send_state(st.LISTENING)
            # 本轮已作废：显式撤掉出声期与兜底 timer。只调 finish_playback 的话，
            # 「已 arm、turn_final 未到」的异常会被 final_gen 闸拒绝，playback_pending 留 True；
            # 若后面没有下一轮，idle 判活恒假、空闲挂断失效（第三轮评审 Minor）。
            s.playback_pending = False
            s._cancel_playback_timer("turn-error")
        finally:
            # 一轮一行：被打断 / 中途异常也打（缺项为 `-`，一眼看出断在哪一环）。
            if utt:
                _log(f"[trace] utt={utt} gen={gen} {trace.line()}")

    async def _llm_sentences(self, gen: int, llm, utterance: str, history: list[dict],
                             conversation_id: str, splitter, texts: dict[int, str],
                             q: asyncio.Queue, media_paths: list[str], asides: list[str],
                             llm_failed: dict, utt: str | None = None,
                             turn_note: str | None = None, trace: TurnTrace | None = None):
        s = self.s
        i = 0
        filt = MediaTagStream()
        seen: set[str] = set()

        async def _emit(text: str):
            nonlocal i
            if not text or gen != s.gen:
                return
            if trace is not None:
                trace.mark("ttft")   # 首个文本分片（同名只认第一次）
            await s.send_json({"type": "response.text.delta", "text": text, "utt": utt})
            for sent in splitter.feed(text):
                if gen != s.gen:
                    break
                texts[i] = sent
                await q.put((i, sent))
                i += 1

        async def _take(paths: list[str]):
            for path in paths:
                if path in seen or gen != s.gen:
                    continue
                seen.add(path)
                notice, delivered = await self._push_media(gen, path)
                if delivered:
                    media_paths.append(path)   # 只有送达才写历史标签
                if notice:
                    asides.append(notice)
                    await s.send_json({"type": "response.text.delta", "text": notice, "utt": utt})

        base = [dict(m) for m in history]   # 超限兜底的还原基线（含本轮用户消息）
        try:
            for attempt in range(2):
                try:
                    async for piece in llm.stream_turn(utterance, history, conversation_id,
                                                       utt=utt, turn_note=turn_note):
                        if gen != s.gen:
                            break
                        text, paths = filt.feed(piece)
                        await _emit(text)
                        await _take(paths)
                    if gen == s.gen:
                        text, paths = filt.flush()
                        await _emit(text)
                        await _take(paths)
                        for sent in splitter.final():
                            texts[i] = sent
                            await q.put((i, sent))
                            _log(f"[turn-dbg] utt={utt} i={i} 收尾句={sent!r}")
                            i += 1
                    break
                except ContextOverflowError:
                    if attempt == 0 and len(base) > 2:
                        keep = max(2, len(base) // 2)
                        s.history[:] = [dict(m) for m in base[-keep:]]
                        history = [dict(m) for m in s.history]
                        _log(f"[session] ctx 超限缩窗 utt={utt} 历史 {len(base)}→{keep} 条")
                        continue
                    raise
        except asyncio.CancelledError:
            raise
        except Exception as e:
            if isinstance(e, ContextOverflowError):
                drop = bool(base) and base[-1].get("role") == "user" \
                    and base[-1].get("content") == utterance
                s.history[:] = [dict(m) for m in (base[:-1] if drop else base)]
                _log(f"[session] ctx 超限回滚 utt={utt} 丢弃本轮用户消息={'是' if drop else '否'}")
            llm_failed["v"] = True
            _log(f"[session] llm 异常 utt={utt}: {type(e).__name__}: {e}")
            await s.send_json({"type": "error", "code": "llm", "utt": utt,
                               "text": f"{type(e).__name__}: {e}", "fatal": False})
        finally:
            await q.put(None)

    async def _push_media(self, gen: int, path: str) -> tuple[str | None, bool]:
        """把一张图/一段视频推下去，返回 `(旁白, 是否送达)`。

        未送达（加载失败 / 分片中途断 / ws 已关）时给一句旁白，并**不**把 `MEDIA:` 留给历史。
        分片中途断时 seq 不回收，另发一条 `media_abort` 控制帧告诉对端「本 seq 作废」。
        """
        s = self.s
        kind = kind_of(path)
        if kind is None or gen != s.gen:
            return None, False
        info, reason = await asyncio.to_thread(load_image_or_video, path)
        if gen != s.gen:
            return None, False
        notice = "（图片发不出去）" if kind == "image" else "（视频发不出去）"
        if info is None:
            _log(f"[session] 媒体未下发 kind={kind} reason={reason}")
            return notice, False
        # 取号必须在进入任何 await 之前、且只取一次：失败/取消时手里有真实号可作废。
        seq = s.take_seq()
        try:
            ok = await s.send_media(gen, info, seq)
        except asyncio.CancelledError:
            # 打断取消：分片可能已落一部分，客户端会留一个永远拼不齐的桶 →
            # 用真实取到的号补 `media_abort`，再让取消继续上抛（不吞、不降级）。
            if not getattr(s.ws, "closed", False):
                await s.send_json({"type": "response.media.abort", "gen": gen,
                                   "seq": seq, "reason": "cancelled"})
            raise
        if not ok:
            _log(f"[session] 媒体下发中途失败 kind={kind} path={path}")
            if not getattr(s.ws, "closed", False):
                # 已取号且可能落了残片：本 seq 作废，客户端应丢弃未拼齐的桶。
                # 号就是 `seq` 本身（媒体自己取到的），不写「当前 s.seq」：分片 await
                # 窗口里 turn 主协程可能已给音频取走新号，写当前值会误丢一段好音频
                # （2026-11-05 实测）。
                await s.send_json({"type": "response.media.abort", "gen": gen,
                                   "seq": seq, "reason": "send_failed"})
            return notice, False
        return None, True

    @staticmethod
    async def _sentence_iter(q: asyncio.Queue):
        while True:
            item = await q.get()
            if item is None:
                return
            yield item
