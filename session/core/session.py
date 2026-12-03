"""Session：一条 WS 连接的全部状态（gen 世代 / seq 序号 / history 环 / VAD）。"""
from __future__ import annotations

import asyncio
import itertools
import re
import time
import uuid

from . import state as st
from .barge import BARGE_SR, BargeJudge
from .endpoint import ends_utterance
from .idle import IdleMixin
from .log import _log
from .outbound import OutboundMixin
from .overrides import sanitize
from .playback import PlaybackMixin
from .slots import (NO_AUTO_SWITCH, FailedAsr, FailedLlm, FailedTts,
                    SlotRegistry, cached_factory_of, factory_of)
from .turn import TurnRunner
from .turngate import Verdict, LANE_BARGE, LANE_IDLE

_ids = itertools.count(1)
# 逐句 ID 的进程内单调计数器：不从 1 每会话重来，重连复用同一 `session_id` 时也不会撞号
# （撞号会让「重复」这个信号失真）。跨进程重启理论上可复用旧号，仅作可观测用途，不做幂等键。
_utt_ids = itertools.count(1)

# 会话恢复：客户端重连时可在 hello 里带回 session_id / history，服务端据此重建上下文。
# 服务端**不落盘**（历史真源在客户端），所以这里只做「一次注入」，连断即忘。
# id 纪律（P1-5，2026-11-05）：`session_id` 会被下游当 Gateway `conversation` 键，
# 所以客户端只能给「叶子 token」，命名空间一律由服务端按 `hello.client` 加
# （`web:` / `android:`），杜绝任意字符串透传，也避免两端撞到同一个键。
_RESTORE_ROLES = {"user", "assistant"}
_ID_TOKEN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")   # 长度帽 + 安全字符集
_ID_NAMESPACES = ("web", "android")
_ID_NS_DEFAULT = "srv"                             # 老客户端不带 client → 不冒充任何平台


def _client_ns(msg: dict) -> str:
    """`hello.client` 决定命名空间；未知/缺失 → `srv`。"""
    client = msg.get("client")
    return client if client in _ID_NAMESPACES else _ID_NS_DEFAULT


def _adopt_session_id(raw, ns: str) -> str | None:
    """客户端带来的 `session_id` → 受控 conversation 键；非法一律返回 None（不采用）。

    三种合法形态：裸 token（补本端前缀）/ 已带本端前缀（重连原样带走）/
    更早版本服务端签发的裸 id（同样补前缀；升级后第一次重连上下文会换键，属一次性迁移）。
    """
    if not isinstance(raw, str):
        return None
    raw = raw.strip()
    if not raw:
        return None
    if _ID_TOKEN.match(raw):
        return f"{ns}:{raw}"
    prefix, sep, token = raw.partition(":")
    if sep and prefix == ns and _ID_TOKEN.match(token):
        return raw
    return None


def _new_session_id(ns: str) -> str:
    """服务端签发：命名空间 + 随机串（32 hex，远低于 64 长度帽）。"""
    return f"{ns}:{uuid.uuid4().hex}"


# 打字输入的长度上限：键盘文本是人明确输入，只做「非空 + 长度上限」这类基本校验
# （**不**过 ASR 幻觉闸，见 `asr/core/filters.py` 的 TextSource）。取 2000 字：远超正常
# 对话，只挡 4MiB 级粘帖直灌 LLM 造成的高延迟/高成本；超限发 error 帧，不静默丢。
TYPED_MAX_CHARS = 2000

# 保留最近音频帧，开流时补推（保住句首）：必须覆盖「preroll 300ms + 起句确认窗
# guard_min_speech_ms 500ms」= 800ms，否则短促的「打断」只剩尾音，识别成「段」。
RECENT_FRAMES = 50  # 50 帧 = 1s

# 二期-4 抖动保护：窗口内 resume 达上限 → 下一次人声退化成「出声即打断」。
# 否则持续回声会「暂停→恢复→暂停」来回抖，比改造前更差。
PAUSE_JITTER_WINDOW_S = 3.0
PAUSE_JITTER_MAX_RESUMES = 2

# 回声判据（ECHO_MIN_CHARS / ECHO_RECENT_SENTENCES / 归一化）已拆至 barge.py。


def _warm_eta_ms(asr) -> int:
    """该「听」档预计预热毫秒（provider 声明的经验值，缺省 3s）。

    给客户端用：切档后主界面要能说「还需约 N 秒」，而不是让用户对着哑麦猜。
    """
    return int(getattr(getattr(asr, "provider", None), "WARM_ETA_MS", 3000))


class Session(OutboundMixin, PlaybackMixin, IdleMixin):
    def __init__(self, ws, services, session_id: str | None = None):
        self.ws = ws
        self.services = services
        self.id = session_id or f"s{next(_ids)}"
        # 会话 id 的命名空间（hello.client 决定；未握手前按 srv）。reset 重签 id 时沿用。
        self.session_ns = _ID_NS_DEFAULT
        self.vad = services.vad_create()
        # VAD 事件级观测（B0，2026-11-08）：每秒一条心跳 + 起句/收句打点。
        # 「它说完我听不见」靠这行日志才能分清是噪声基线抬高还是阈值档位不对。
        _set_trace = getattr(self.vad, "set_trace", None)
        if callable(_set_trace):
            _set_trace(lambda kind, **f: _log(
                "[vad] " + kind + " " + " ".join(f"{k}={v}" for k, v in f.items())))
        self.sentence_cfg = services.sentence_cfg
        self.history: list[dict] = []
        self.turn: asyncio.Task | None = None
        self._warmup_tasks: set[asyncio.Task] = set()  # close 时统一 cancel+await
        self.gen = 0
        self.seq = 0
        self._speaking = False
        self.state = st.IDLE
        self.greeted = False
        # 按连接覆盖（hello.overrides）：**只影响自己这一路**，不动 services、不改 config。
        # 空 dict = 完全走 config.yaml（缺省行为零变化）。键/值已在 sanitize 里过白名单。
        self.overrides: dict[str, str] = {}
        # 本会话实际使用的引擎：默认共享 config 那对；hello 选了语音档位才换成
        # 该档的实例（**不动 services**，别人不受影响）。turn/流式判定一律读这里。
        self.asr = services.asr
        self.tts = services.tts
        # ASR 未就绪告警的「上次已报状态」：只在状态变化时落一行，避免每句刷屏，
        # 但不许完全静默（2026-11-12：静默丢句导致「说话没反应且查无日志」）。
        self._asr_warn_state: str | None = None
        # 档位唯一入口（注册式）：三个槽只在这里注册一次，此后所有「取引擎」都走
        # `self.engines.get(slot, name)`；装配失败 = 失败桩 + 登记，不换档。
        # 以后要做「切换档 / 失败档兜底」，只改 `session/core/slots.py` 的 get()。
        self.engines = SlotRegistry()
        self.engines.register(
            "asr", default=lambda: services.asr,
            resolve=factory_of(services, "asr_for", "听"), on_fail=FailedAsr)
        self.engines.register(
            "tts", default=lambda: services.tts,
            resolve=factory_of(services, "tts_for", "说"), on_fail=FailedTts)
        self.engines.register(
            "llm", default=lambda: services.llm,
            resolve=cached_factory_of(services, "llm_create", "llm_engines", "大脑"),
            on_fail=FailedLlm)
        self.last_transcript: str | None = None  # 会话级 ASR 复读去重基准
        # 最近一次「用户说话」的声学旁路信息：模型自带才有，拿不到就是 None。
        # 情绪只作为**当轮**语气提示交给 LLM（不写历史、不落盘、不参与任何判定/时序/TTS）。
        self.user_emotion: str | None = None
        self.user_audio_event: str | None = None
        self._slicer = services.audio.make_slicer()
        # 打断策略：auto=关键词 或（持续人声+实义转写）；keyword=只认关键词；off=只留手动
        self.barge_mode = getattr(services, "barge_mode", "auto")
        # 打断裁决域（2026-11-06 拆出，判定真源在 barge.py）：本类只保留委托面与
        # 发帧/转写编排（interrupt 写 gen/ws，留在这边）。
        self.barge = BargeJudge(
            keywords=getattr(services, "barge_keywords", ["打断"]),
            min_audio_s=getattr(services, "barge_min_audio_s", 0.3),
            min_voice_ms=getattr(services, "barge_min_voice_ms", 500),
            min_text_chars=getattr(services, "barge_min_text_chars", 2))
        # 误判窗口（I4）：起音后这么久内没有任何实义转写 → 判为假打断，从断点续播。
        # 对齐 LiveKit `false_interruption_timeout` 的量级，取低值换响应速度。
        self.false_interruption_ms = int(
            getattr(services, "barge_false_interruption_ms", 1500))
        # 误打断续播（2026-11-14）：切 CUT 后这么久没有新语音、且新轮没出音频 →
        # 取消新轮并从断点续播；客户端保留未播队列的上限写进 interrupt.retain_ms。
        self.resume_after_cut_ms = int(
            getattr(services, "barge_resume_after_cut_ms", 2000))
        self.resume_retain_ms = int(
            getattr(services, "barge_resume_retain_ms", 8000))
        self._resume_task: asyncio.Task | None = None
        # 说话期累计有声字节（自动档第二道闸）：只看真实推入的帧，不含墙钟里的静音。
        self._voice_since: float | None = None
        self._voice_bytes: int = 0
        self._voice_last_ms: int = 0
        # 本轮已**完整下发音频**的 TTS 整句（I3 截断记账：打断时只把这些写进 history，
        # 整句近似、不做字符级截断）。新一轮开始清空。
        self._spoken: list[str] = []
        # 本轮已下发的音频时长（秒）：playback 兜底必须在「真的播完」之后才触发，
        # 否则 3s 的 cap 会把长回答从中间掐断（评审 Critical 1，2026-11-08）。
        self._turn_audio_s: float = 0.0
        # 上一轮被打断的一次性作废提示；下一轮交给 LLM 作 turn_note 后即清空。
        self._abandon_note: str | None = None
        # 出声期状态（playback_pending / _playback_timer / playback_cap_s / final_gen）
        # 由 playback.py 统一初始化；interrupt / close / start_turn 也直接读写这些字段。
        self._init_playback()
        # 二期-4「先暂停后裁决」：出声期听到人声先闭嘴（**不取消生成**），
        # 一个裁决窗（复用 barge.min_voice_ms=500ms）内按 ASR 判真打断还是误判。
        self.paused = False
        self._pause_task: asyncio.Task | None = None
        self._pause_started: float | None = None
        # 抖动保护：3s 内已 resume 两次 → 下一次人声直接打断（否则回声会「暂停→恢复」抖动）
        self._resume_marks: list[float] = []
        # 空闲挂断（session/core/idle.py）：0 = 关闭，缺省行为与改造前一致
        self._init_idle()
        self._start_idle_watch()
        # 边说边识别：VAD 起句即开流，逐帧推音频，收句时文本基本已就绪
        self.stream = None
        self._partial_sent = ""  # 已推给客户端的累积字幕，变了才再发
        self._partial_text = ""  # 本句 ASR 最新 partial（判停语义判据只读它，不下发）
        # 本句「definite 判停」只落一行日志（判据每帧都被问，不刷屏）
        self._endpoint_definite_logged = False
        # 判停观测（2026-11-22）：VAD 在静音满 endpoint_min_ms 后才来问判据，
        # 记首次询问时刻 → definite 到来时可算「距本地静音满下限又等了多久」。
        self._endpoint_judge_t0: float | None = None
        # 打断判定的「上一次已落盘文本」：同句重复 partial 不重复刷日志。
        self._last_barge_norm = ""
        self._recent: list[bytes] = []
        self.said_sentences: set[int] = set()  # 流式下同一句多分片，防文本重复累加

    # 下行三帧（send_json / send_audio / send_media）在 outbound.py（OutboundMixin），
    # 本类直接继承，调用点与语义不变；seq 仍由本类持有（turn/interrupt 也读写它）。
    def next_utt(self) -> str:
        """给一句用户话发号：`<session_id>-u<n>`（进程内单调，重连同会话也不撞号）。

        只用于**可观测/对账**（同一句是否被重复投递、落在上游哪条请求），
        **不做幂等去重**：重复照常发送，由同一 id 出现在多处而暴露出来。
        """
        return f"{self.id}-u{next(_utt_ids)}"

    async def send_state(self, v: str, session_id: str | None = None,
                         utt: str | None = None):
        """状态帧。`session_id` 只在换新会话（reset）时带：客户端据此更新本地台账键。
        `utt` 在轮内状态（transcribing/thinking/speaking）带：客户端/日志按句对账。"""
        self._touch_activity()   # 状态迁移 = 对话仍在推进（空闲挂断基准）
        self.state = v
        payload = {"type": "session.state", "v": v}
        if session_id:
            payload["session_id"] = session_id
        if utt:
            payload["utt"] = utt
        await self.send_json(payload)

    @property
    def llm_engine(self):
        """本会话用的 LLM 引擎：默认共享实例；`overrides.llm` 指定档位 → 按档取/建。

        纪律：
         - 取引擎**只走统一入口** `self.engines`（注册见 `__init__`）：成功 = 真引擎，
           失败 = 失败桩 + 登记，由 `on_hello` 统一上报；这里不写 try/except、不换档。
         - 档位名只可能来自**服务端菜单**（config 里 enabled 且非 fake 的 provider），
           客户端传什么都先过 sanitize，所以这里不需要再校验一遍。
         - 建实例失败（缺 key / base_url 拼错）→ **不换档**（2026-11-14 主人拍板）：
           保留 `overrides['llm']`，请用户自己到设置里切（绝不静默用默认档）。
         - 引擎按档名缓存：第二个连上来的同档客户端复用，不是每连接一份。
        """
        return self.engines.get("llm", self.overrides.get("llm"))

    @property
    def base_mood(self) -> str | None:
        """按连接覆盖的语气（「说」槽的 params.mood，**只顶 P4 兜底层**）。

        None = 用 config 的 `tts.emotion.base_mood`（缺省行为零变化）。
        """
        return ((self.overrides.get("params") or {}).get("tts") or {}).get("mood")

    @property
    def base_speaker(self) -> str | None:
        """按连接覆盖的音色（「说」槽的 params.speaker，菜单键 → voice_type）。

        None = 用 config 里那一环自己的 `speaker`（缺省行为零变化）。
        映射表跟随**本会话实际的 tts 引擎**，不跨 provider 借音色。
        """
        key = ((self.overrides.get("params") or {}).get("tts") or {}).get("speaker")
        if not key:
            return None
        maps = getattr(self.services, "speaker_maps", None) or {}
        return (maps.get(getattr(self.tts, "active_name", None)) or {}).get(key)

    @property
    def history_turns(self) -> int:
        """本会话的上下文窗口（消息条数）：客户端覆盖 > 档位/引擎声明 > 全局缺省。

        覆盖来自 `hello.params.llm.history_turns`（菜单只在 provider 自己声明了
        `history_turns` 时才下发这个参数）。不改共享引擎实例，避免串会话。
        """
        raw = ((self.overrides.get("params") or {}).get("llm") or {}).get("history_turns")
        try:
            n = int(raw) if raw is not None else 0
        except (TypeError, ValueError):
            n = 0
        return n if n > 0 else int(getattr(self.llm_engine, "history_turns", 20) or 0)

    def trim_history(self):
        n = self.history_turns
        if len(self.history) > n:
            del self.history[:-n]

    # ---------------------------------------------------------------- 握手
    async def on_hello(self, msg: dict):
        svc = self.services
        self.greeted = True
        # 每次握手重新裁决档位：清掉上轮的失败登记与失败桩（重连可能已改好配置）。
        self.engines.reset()
        # 覆盖必须在 ready **之前**落定：ready 要回显「最终生效值」，客户端 dumb 执行。
        # 而且要先于 restore：恢复截尾按**本会话实际引擎**的 history_turns（lane 可能不同），
        # 否则一次重连里恢复按全局截、随后每轮 trim 又按 lane 再截（同一语义两套窗口）。
        self.overrides, dropped = sanitize(msg.get("overrides"),
                                           getattr(svc, "override_menu", None))
        if dropped:
            _log(f"[session] hello.overrides 丢弃 {dropped}（不在服务端菜单里）")
        if "barge" in self.overrides:
            self.barge_mode = self.overrides["barge"]
        self.restore(msg)
        # 每次 hello 先把引擎复位到 config 默认，再按「听 / 说」选中项覆盖（重连语义一致）
        self.asr, self.tts = svc.asr, svc.tts
        self._apply_engines()
        eng = self.llm_engine
        await self.send_json({
            "type": "session.ready",
            "protocol": svc.protocol_version,
            "session_id": self.id,
            "asr": {"state": self.asr.state(), "provider": self.asr.provider_name},
            "llm": {"provider": eng.provider_name, "model": eng.model},
            "tts": self.tts.chain_status(),
            "client": {"barge_in_rms": svc.barge_in_rms, "frame_ms": svc.frame_ms,
                       "barge_mode": self.barge_mode,
                       # 当前生效的关键词表：设置页要告诉用户「说哪几个词能打断」
                       # （老客户端不认该字段 → 忽略，语义零变化）
                       "barge_keywords": list(self.barge.keywords),
                       "turn_final": True},  # 能力位：整轮音频下发完毕后发 turn_final 定界帧
                       # （老服务端没有 → 客户端保持旧去抖；有 → 启用严格门控，杜绝丢句）
            # 客户端按菜单渲染选项、按 active 回显选中项 —— 选项真源在服务端，
            # 手机不硬编码 provider 名。active 只含**真正生效**的覆盖。
            "overrides": {"active": self.overrides,
                          "menu": getattr(svc, "override_menu", None) or {}},
        })
        if self.asr.state() != "ready":
            await self.send_json({"type": "session.warming", "component": "asr",
                                  "state": self.asr.state(),
                                  "eta_ms": _warm_eta_ms(self.asr)})
        # 装配失败的档：ready 之后逐条如实报（客户端据此弹窗请用户去设置里切）。
        for code, name, reason in self.engines.failures:
            await self._report_slot_failed(code, name, reason)

    async def _report_slot_failed(self, code: str, name: str, reason: str) -> None:
        """档位装配失败 → **只报告，绝不自动换档**（2026-11-14 主人拍板）。

        用户选的档可能是有额度 / 付费的一档：服务端擅自回落默认档 = 替用户花钱、
        替用户做选择。这里保持用户原选择（`overrides` 不动），把「哪个槽、哪个档、
        为什么、请手动切」如实写进 error，客户端据此弹一次提示框。
        """
        label = {"asr": "听", "tts": "说", "llm": "大脑"}.get(code, code)
        _log(f"[session] {code} 档 {name} 装配失败，保持用户选择，不自动切换")
        await self.send_json({
            "type": "error", "code": code, "fatal": False,
            "text": f"「{label}」档 {name} 加载失败（{reason}）{NO_AUTO_SWITCH}",
            "overrides": {"active": self.overrides}})

    def _apply_engines(self) -> None:
        """按 hello 选中的「听 / 说」换本会话引擎（**不动 services**）。

        纪律：
         - 取引擎**只走统一入口** `self.engines.get()`：成功 = 真引擎，失败 = 失败桩
           + 登记（`slots.py` 负责），握手后由 `on_hello` 统一下发 error。
           本方法不写 try/except、不换档 —— 以后加「失败档兜底」也只改统一入口。
         - 首次用到才装配（本地模型不在启动期加载），factory 内缓存。
         - **不在 hello 同步路径等模型加载**：建好就发 ready，asr.state 如实报
           `warming`；预热交给后台 task（同一引擎并发只跑一次，见 `_kick_warmup`）。
         - 「说」是单引擎：选中哪环就只有哪环，失败这一句无声，不跨引擎兜底。
        """
        svc = self.services
        name = self.overrides.get("asr")
        self.asr = self.engines.get("asr", name)
        if name and self.asr is not svc.asr:
            _log(f"[session] 听 = {self.asr.provider_name}")
            if not self.engines.failed("asr", name) and self.asr.state() != "ready":
                self._kick_warmup(self.asr, f"asr:{name}")

        name = self.overrides.get("tts")
        self.tts = self.engines.get("tts", name)
        if name and self.tts is not svc.tts:
            _log(f"[session] 说 = {self.tts.active_name}")

    def _kick_warmup(self, asr, label: str) -> None:
        """后台预热：per-engine 标记保证同一引擎并发只跑一次（多连接不重复加载）。

        warmup 抛错只记一行日志 —— 预热失败不等于握手失败，会话层不受影响。
        """
        task = getattr(asr, "_voice_warmup", None)
        if task is not None and not task.done():
            return

        async def run():
            try:
                await asr.warmup()
            except asyncio.CancelledError:
                raise
            except Exception as e:
                _log(f"[session] {label} 预热失败（后台）: "
                     f"{type(e).__name__}: {e}")
                cause = e.__cause__
                if cause is not None:
                    _log(f"[session] {label} 预热失败根因: "
                         f"{type(cause).__name__}: {cause}")
                await self._report_asr_failed(asr, label, e)
            else:
                # 预热成功：明确告诉客户端「可以说了」，别让「加载中」提示一直挂着。
                await self.send_json({"type": "session.warming", "component": "asr",
                                      "state": "ready", "eta_ms": 0})

        task = asyncio.create_task(run())
        asr._voice_warmup = task
        self._warmup_tasks.add(task)
        task.add_done_callback(self._warmup_tasks.discard)

    async def _report_asr_failed(self, asr, label: str, exc: Exception) -> None:
        """切档预热失败 → **只报告，绝不自动换档**（2026-11-12 主人拍板红线）。

        用户选的「听」档可能是有额度 / 付费的那一档：服务端擅自换档 = 替用户花钱、
        替用户做选择。失败时保持用户原选择、保留 `overrides['asr']`，把
        「哪个档、为什么、请手动切」如实写进 error 与状态条。
        """
        if self.asr is not asr:
            return                        # 期间已切去别的档，不抢回来
        name = label.split(":", 1)[-1]
        _log(f"[session] asr 档 {name} 预热失败，保持用户选择，不自动切换")
        await self.send_json({
            "type": "error", "code": "asr", "fatal": False,
            "text": f"「听」档 {name} 加载失败（{type(exc).__name__}: {exc}）；"
                    f"不会自动切换，请在设置里改选其它档",
            "overrides": {"active": self.overrides}})
        await self.send_json({"type": "session.warming", "component": "asr",
                              "state": "failed", "eta_ms": 0})

    def restore(self, msg: dict) -> None:
        """握手期可选会话恢复：客户端带回 session_id / history，据此重建上下文。

        纪律：
         - **不信任客户端带来的任何东西**：id 只当叶子 token（限字符集/长度，前缀由服务端按
           `hello.client` 加），逐条校验 role/content，非法的一律跳过，
           **绝不因畸形数据让握手失败**。
         - 只认 user/assistant；system 不接受（人格在服务端配，不能由客户端改）。
         - 长度按**本会话实际引擎**的 `history_turns` 截尾（增量实例 Trim：保留最后 N 条），
           与每轮 `trim_history` 同一真源（lane 窗口与全局不同时不得按全局截）。
         - 老客户端不带这两个字段 → 这里一次都不进，行为与改造前完全一致。
        """
        sid = msg.get("session_id")
        ns = _client_ns(msg)
        self.session_ns = ns
        adopted = _adopt_session_id(sid, ns)
        if adopted is not None:
            self.id = adopted
        else:
            if sid not in (None, ""):
                _log(f"[session] hello.session_id 未采用（格式/跨端）：{str(sid)[:32]!r}")
            # 没带或非法 → 服务端签发受控键（命名空间 + 随机串），绝不让客户端字符串透传
            self.id = _new_session_id(ns)
        hist = msg.get("history")
        if not isinstance(hist, list):
            return
        take = int(self.history_turns or 0)
        if take <= 0:
            return
        restored = []
        for m in hist[-take:]:
            if not isinstance(m, dict):
                continue
            role, content = m.get("role"), m.get("content")
            if role not in _RESTORE_ROLES:
                continue
            if not isinstance(content, str) or not content.strip():
                continue
            restored.append({"role": role, "content": content.strip()})
        if not restored:
            return
        self.history = restored
        # 复读去重基准**不跟着恢复**：`asr/core/filters.py` 是「与上一条完全相等即丢」，
        # 把历史末句当基准会把重连后的第一次复述直接吞掉（原注释的因果是反的）。
        # 基准只在本次连接内逐轮推进（turn.py 每轮收句后写 `last_transcript`）。
        self.last_transcript = None
        _log(f"[session] 会话恢复 {self.id}：注入 {len(restored)} 条历史")

    # ---------------------------------------------------------------- 控制
    async def on_ctl(self, msg: dict):
        t = msg.get("type")
        if t == "session.hello":
            await self.on_hello(msg)
        elif t == "input.barge_in":
            await self.interrupt(source="client")
        elif t == "output.playback_done":
            # 客户端播完（播放队列排空）：此时才真正离开「出声期」。
            # fail-closed：gen 必须是 int（bool 也是 int 子类，一并拒），否则无法归属世代。
            gen = msg.get("gen")
            if not isinstance(gen, int) or isinstance(gen, bool):
                _log(f"[session] playback_done 拒收：gen 非 int（{type(gen).__name__}）")
                return
            await self.finish_playback(gen)
        elif t == "input.flush":
            # 半截句被强制收走：判据不许留到下一句（下一句开流时再注入）。
            # 注意：flush 不关流，若不撤判据，下一句会读到上一段的残留 partial 而提前收句。
            self._drop_endpoint_judge()
            pcm = self.vad.flush()
            if pcm is not None:
                await self.start_turn(pcm.tobytes())
        elif t == "session.reset":
            await self.interrupt(source="reset")
            self.history.clear()
            self.last_transcript = None
            # reset = 换新会话（下面还会换 id）：「上一轮作废」提示指向的旧 conversation
            # 已经不再使用，带上它只会让新会话第一轮莫名其妙。
            self._abandon_note = None
            self.barge.reset()      # 会话级复位：残留关键词不得剥到下一句；回声基准一并作废
            self._drop_endpoint_judge()   # 判据状态一并作废（否则旧 partial 会提前收下一句）
            self.vad.reset()
            # P1-5：reset = 换新会话 —— 换 id 才能让 Gateway 侧 conversation 不再指向旧会话。
            self.id = _new_session_id(self.session_ns)
            await self.send_state(st.IDLE, session_id=self.id)
        elif t == "ping":
            await self.send_json({"type": "pong", "ts": msg.get("ts")})
        elif t == "input.text":
            # 打字输入（客户端键盘）：跳过 ASR 直接进 LLM。
            # 与语音同一条 turn 流水线（同样的分句/TTS/打断），区别只是没有 PCM，
            # 且**不过** ASR 幻觉闸（复读去重/blocklist/置信度会把人打的字静默吞掉）。
            raw = msg.get("content")
            content = raw.strip() if isinstance(raw, str) else ""
            if not content:
                return
            if len(content) > TYPED_MAX_CHARS:
                _log(f"[session] 打字超长未发送 len={len(content)} > {TYPED_MAX_CHARS}")
                await self.send_json({"type": "error", "code": "text_too_long",
                                      "fatal": False,
                                      "text": f"消息超过 {TYPED_MAX_CHARS} 字上限，未发送"})
                return
            if self._turn_active() or self.speaking:
                await self.interrupt(source="text")  # 新消息抢占旧轮（与 VAD 抢占同语义）
            await self.start_typed_turn(content)

    # ---------------------------------------------------------------- 上行音频
    def _turn_active(self) -> bool:
        return self.turn is not None and not self.turn.done()

    def _guard_mode(self) -> str:
        """打断分级：SPEAKING→soft（短确认窗，短插话/真打断都能快速进文本）；
        THINKING/TRANSCRIBING（turn 在途未出声）→hard（长确认窗，噪声掐不死思考中的轮次）；
        空闲→off。"""
        if self.speaking:
            return "soft"
        return "hard" if self._turn_active() else "off"

    async def on_audio(self, data: bytes):
        import numpy as np
        # 麦开着才有「静默」可言：没帧 = 麦克风关着，空闲挂断不计时
        self._note_audio()
        # 即时打断主通道在客户端本地掐播（barge_in 控制帧），服务端 VAD 是双保险兜底。
        for frame in self._slicer.push(data):
            self._recent.append(frame)
            if len(self._recent) > RECENT_FRAMES:
                del self._recent[0]
            arr = np.frombuffer(frame, dtype=np.int16)
            ev, pcm = self.vad.push(arr, barge_guard=self._guard_mode())
            if self._voice_since is not None:
                self._voice_bytes += len(frame)   # 有声计时只认真实推入的帧
            if ev == "start":
                self._voice_since = time.monotonic()
                self._voice_bytes = len(frame)
                self._last_barge_norm = ""   # 新一句：忽略日志可以重新落一行
                # 新语音 = 打断成立：2s 静默续播的窗口就此作废。
                self._cancel_resume_timer("speech")
                if not self._turn_active() and not self.speaking:
                    await self.send_state(st.LISTENING)
                # 起句即开流式识别：后续帧边说边推，收句时文本已就绪
                await self._open_stream()
                # 二期-4：出声期听到人声先闭嘴（不取消生成），裁决窗内再决定去留。
                # 只在有流式 ASR 时启用：没有 partial 就没法在窗内裁决，退回改造前行为。
                if (self.speaking and self.stream is not None
                        and self.barge_mode in ("keyword", "auto")):
                    if self._pause_degraded():
                        # 抖动保护：退化回改造前行为（**不暂停**，裁决成立才打断），
                        # 避免回声持续时「暂停→恢复→暂停」来回抖。
                        _log("[session] pause 抖动保护：3s 内 resume 已达上限，"
                             "退化成不暂停（裁决成立才打断）")
                    else:
                        await self._pause_for_barge()
            # 边说边推（兼边说边判打断）
            if self.stream is not None:
                await self._feed_stream(frame)
            if ev == "end" and pcm is not None:
                self._voice_last_ms = self._voice_ms()
                self._voice_since = None
                await self._on_vad_end(pcm)

    # ---------------------------------------------------------------- 边说边识别
    async def _open_stream(self):
        if self.stream is not None or not self.asr.can_stream():
            return
        try:
            # 专名偏置：每句开流时按**当前**历史重算一次（火山 corpus.context）。
            # 老引擎没有该方法 → 不传，行为与改造前一致。
            kws: dict = {}
            if hasattr(self.asr, "build_corpus_context"):
                ctx = self.asr.build_corpus_context()
                if ctx:
                    kws["context"] = ctx
            self.stream = await self.asr.open_stream(**kws)
            self._partial_sent = ""
            self._last_barge_norm = ""   # 新一句：忽略日志可以重新落一行
            # 有流式才有文本 → 判停双窗（二期-3）只在这条路上成立；
            # 打开失败/无流式能力时不注入，VAD 回到 silence_ms 单窗（行为与改造前一致）。
            self._install_endpoint_judge()
            for f in self._recent:  # 补推开流前的预卷帧，保住句首
                await self.asr.feed_stream(self.stream, f)
        except Exception as e:
            # 开流已成功、预卷 feed 再抛 → 必须 abort 远端句柄，不能只置空
            # （质量评审 #1：修前泄漏火山 WS）。open 本身失败时 stream 仍是 None，abort 无操作。
            _log(f"[session] asr 流式打开失败，回落整句: {type(e).__name__}: {e}")
            await self._abort_stream()

    async def _feed_stream(self, frame: bytes):
        try:
            await self.asr.feed_stream(self.stream, frame)
        except Exception as e:
            _log(f"[session] asr 流式推帧失败: {type(e).__name__}: {e}")
            await self._abort_stream()
            return
        try:
            text = await self.asr.drain_stream(self.stream)
        except Exception:
            return
        self._partial_text = text or ""     # 判停判据的唯一输入（vad 只持有回调，不存文本）
        # 出声期 / 思考期：partial 一到就判打断，不等整句说完（打断延迟大头在这）。
        # 思考期没有音频可停，但在途 LLM 轮可以取消 —— 用户明确要求「它想的时候也能打断」。
        if (self.speaking or self._turn_active()) and self.barge_mode in ("keyword", "auto"):
            await self._barge_from_text(text)
        await self._emit_partial(text)

    # --- 打断裁决委托面（判定真源在 barge.py，2026-11-06 拆出）---
    # 只留生产路径在用的入口（turn.py 读回声基准）；判据自己的状态（hits / keywords /
    # min_audio_s）一律经 `self.barge` 访问，本类不再透传——透传等于把刚封起来的状态
    # 重新变成可外部整体改写的后门。

    @property
    def ai_recent_sentences(self) -> list[str]:
        return self.barge.ai_recent_sentences

    def _note_ai_sentence(self, sent: str):
        self.barge.note_ai_sentence(sent)

    def _echo_verdict(self, norm: str) -> bool:
        """这句是不是外放回声（统一闸的 ECHO 态；字幕/裁决窗共用）。"""
        return self.barge.classify(norm, lane=LANE_BARGE)[0] is Verdict.ECHO

    def _voice_ms(self, pcm: bytes | None = None) -> int:
        """有声时长（毫秒）：全是**真实推入的音频**，不含墙钟里的静音。

        收句路径优先用整句 pcm（不含尾部判停静音）；partial 路径用起句后累积的帧字节。
        早期实现拿「起句到现在的墙钟」算，会把一声 300ms 的咳嗽量成 1.1s 骗过第一道闸。
        """
        if pcm is not None:
            return int(len(pcm) / 2 / BARGE_SR * 1000)
        if self._voice_since is None:
            return self._voice_last_ms
        return int(self._voice_bytes / 2 / BARGE_SR * 1000)

    def _barge_decide(self, norm: str, *, lane: str,
                      voice_ms: int | None = None) -> tuple[str, str] | None:
        """按当前档位裁员：统一闸判定 REAL 后，再按档位决定要不要认。

        `auto` = 关键词或（时长+字数）都认；`keyword` = 只认关键词（voice 判决一律丢弃）；
        `off` 不会走到这里。返回 `("keyword", 词)` / `("voice", 详情)`。
        """
        if self.barge_mode == "off":
            return None
        ms = self._voice_ms() if voice_ms is None else voice_ms
        verdict, detail = self.barge.classify(norm, lane=lane, voice_ms=ms)
        if verdict is not Verdict.REAL:
            return None
        if detail.startswith("keyword:"):
            return "keyword", detail[len("keyword:"):]
        if self.barge_mode == "keyword":
            return None
        if detail.startswith("voice:"):
            return "voice", detail[len("voice:"):]
        return "voice", detail

    @staticmethod
    def _strip_keywords(text: str, hits: list[str]) -> str:
        return BargeJudge.strip_keywords(text, hits)

    async def _emit_partial(self, text: str):
        """累积字幕变了才下发。final=false，客户端原地改气泡，不入历史。"""
        text = (text or "").strip()
        if not text or text == self._partial_sent:
            return
        norm = "".join(text.split())
        if self._echo_verdict(norm):
            return  # 外放回声，不把 AI 自己的话显示成用户字幕
        self._partial_sent = text
        await self.send_json({"type": "input.transcript", "text": text, "final": False})

    async def _drop_caption(self):
        """这句不进对话（咳嗽/未命中）：撤掉未定稿气泡。"""
        if not self._partial_sent:
            return
        self._partial_sent = ""
        await self.send_json({"type": "input.transcript", "text": "", "final": True})

    async def _publish_final(self, text: str):
        """不进 LLM 的一句（只说了「打断」）也要把字幕定稿，避免气泡一直停在中间结果。"""
        text = (text or "").strip()
        self._partial_sent = ""
        if text:
            await self.send_json({"type": "input.transcript", "text": text, "final": True})

    async def _barge_from_text(self, text: str):
        if not text:
            return
        norm = "".join(text.split())
        verdict = self._barge_decide(norm, lane="partial")
        if not verdict:
            # 真机排障要能回答「为什么没打断」：把 ignore 的原因也落一行，
            # 同一句只记一次（partial 会反复喂同一段文本）。
            if norm and norm != self._last_barge_norm:
                self._last_barge_norm = norm
                v, detail = self.barge.classify(norm, lane=LANE_BARGE,
                                                voice_ms=self._voice_ms())
                _log(f"[session] barge 边说边判忽略 verdict={v.value} detail={detail} "
                     f"partial={norm!r}")
            return
        kind, detail = verdict
        # phase 是排障关键：思考期没有音频可停，打断只是取消在途轮；
        # 出声期打断还要停播 + 截断助手记录（台账据此区分「为什么没停声」）。
        phase = "speaking" if self.speaking else "thinking"
        if phase == "thinking" and kind == "voice":
            # 思考期（上一轮还在生成、一个字没出）不按 partial 判 voice 打断：
            # 用户话说到「关于」两个字就掐掉在途轮，等于把「补充/改口」误当插话
            # （2026-11-14 真机）。等收句用完整文本再判：届时没出声 = 正常换轮，
            # 已出声 = 真打断，两种都不会只凭两个字抢跑。
            if norm != self._last_barge_norm:
                self._last_barge_norm = norm
                _log(f"[session] barge 边说边判延后 kind=voice detail={detail} "
                     f"phase=thinking partial={norm!r}（等收句再判）")
            return
        _log(f"[session] barge 边说边判命中 kind={kind} detail={detail} "
             f"phase={phase} partial={norm!r}")
        if kind == "keyword":
            # 刻意不关流：用户后半句（「打断，帮我讲个笑话」）继续走同一条流，
            # 收句直接拿文本，省掉一次整句 ASR 的 1.3s。
            self.barge.note_hit(detail)   # partial 是累积文本，同一关键词反复命中（入列去重）
            await self.interrupt(source=f"keyword:{detail}")
        else:
            await self.interrupt(source=f"voice:{detail}")

    async def _abort_stream(self):
        s, self.stream = self.stream, None
        self._drop_endpoint_judge()
        if s is not None:
            try:
                await self.asr.abort_stream(s)
            except Exception:
                pass

    # --- 判停语义判据（二期-3）：判定真源在 endpoint.py，这里只做装配与取值 ---
    def _endpoint_judge(self) -> bool | None:
        """VAD 在静音满下限时来问：「这句说完了吗？」（同步、只读）。

        取值顺序（2026-11-16）：
          ① ASR 自己给出语义定稿（火山 `definite: true`）→ 直接信它，这是**语义判停**；
             —— 火山默认走语义分句，比我们本地数静音更懂「说没说完」；
          ② 拿不到 definite（A 档 sensevoice 整句 / 断流 / 老帧）→ 回落本地规则
             `ends_utterance`（行为与改造前完全一致）。
        None = 还没有 partial（ASR 没出字）→ VAD 退回 `silence_ms` 单窗。
        """
        if self._endpoint_judge_t0 is None:
            self._endpoint_judge_t0 = time.monotonic()
        asr_done = getattr(self.stream, "definite", None) if self.stream is not None else None
        if asr_done is True and self._partial_text:
            if not self._endpoint_definite_logged:
                self._endpoint_definite_logged = True
                # 本地下限窗（判据从这一刻起才会被问）+ 之后又等的时间 = 真实判停延迟
                min_ms = int(getattr(self.vad, "endpoint_min_frames", 0)
                             * getattr(self.vad, "frame_ms", 0))
                tail_ms = int((time.monotonic() - self._endpoint_judge_t0) * 1000)
                _log(f"[session] 判停 definite（ASR 语义定稿）"
                     f"definite_ms={min_ms + tail_ms} text={self._partial_text!r}")
            return True
        return ends_utterance(self._partial_text)

    def _install_endpoint_judge(self) -> None:
        setter = getattr(self.vad, "set_endpoint_judge", None)
        if callable(setter):
            self._partial_text = ""
            self._endpoint_definite_logged = False   # 新一句：definite 日志重新落一行
            self._endpoint_judge_t0 = None           # 新一句：延迟从本句首次询问重新计
            setter(self._endpoint_judge)

    def _drop_endpoint_judge(self) -> None:
        setter = getattr(self.vad, "set_endpoint_judge", None)
        if callable(setter):
            setter(None)
        self._partial_text = ""
        self._endpoint_judge_t0 = None

    async def _on_vad_end(self, pcm):
        """收句：流式路径直接拿已攒的文本；失败/无流式则回落整句。"""
        pcm_bytes = pcm.tobytes()
        hits = self.barge.take_hits()
        self._drop_endpoint_judge()   # 本句已收，判据不留到下一句（下一句开流时再注入）
        if self.stream is not None:
            s, self.stream = self.stream, None
            text = ""
            meta = None
            finish_ok = False
            try:
                if hasattr(self.asr, "finish_stream_with_meta"):
                    text, meta = await self.asr.finish_stream_with_meta(s)
                else:  # 老引擎：行为与之前完全一致（meta 保持 None）
                    text = await self.asr.finish_stream(s)
                finish_ok = True
            except Exception as e:
                _log(f"[session] asr 流式收尾失败，回落整句: {type(e).__name__}: {e}")
            if hits:
                # 已边说边打断过：剥掉关键词，剩下的才是用户真正要说的话
                rest = self._strip_keywords(text, hits)
                if not rest and not finish_ok:
                    # 流式收尾没拿到文本（失败）→ 整句 ASR 兜底，避免把后半句丢掉
                    rest = self._strip_keywords(await self._slow_transcribe(pcm_bytes),
                                                hits)
                if not rest:
                    await self._publish_final(text)  # 只说了「打断」→ 不进 LLM，字幕定稿
                    return
                await self.start_turn(pcm_bytes, text=rest, meta=meta)
                return
            if self.speaking and self.barge_mode in ("keyword", "auto"):
                await self._barge_judge(text, voice_ms=self._voice_ms(pcm_bytes),
                                        pcm=pcm_bytes)
                return
            if text:
                # 空闲期唯一入闸点（2026-11-14）：回声 / 纯附和不再开轮，
                # 否则喇叭余音会让 AI 自问自答。短指令（「走」「停」）在 idle lane 放行。
                norm = "".join(text.split())
                verdict, detail = self.barge.classify(norm, lane=LANE_IDLE)
                if verdict is not Verdict.REAL:
                    _log(f"[session] idle 闸拦截 verdict={verdict.value} "
                         f"detail={detail} text={norm!r}")
                    await self._drop_caption()
                    return
                _log(f"[session] idle 开轮 verdict=real detail={detail} text={norm!r}")
                await self.start_turn(pcm_bytes, text=text, meta=meta)
                return
        # 回落：整句 ASR（无流式能力 / 流式给空）
        if self.speaking and self.barge_mode in ("keyword", "auto"):
            await self._keyword_barge(pcm_bytes)
            return
        # 先转写再决定要不要开轮：空转写（磕碰/瞬态噪声）不得抢占在途轮 ——
        # 否则思考中的回答会被一声磕碰直接掐掉；同时补上流式路径同一套 idle 闸，
        # 避免「啊」这类纯附和绕过闸门把旧问题再答一遍。
        text = await self._slow_transcribe(pcm_bytes)
        norm = "".join((text or "").split())
        if not norm:
            _log("[session] idle 空转写丢弃（不抢占在途轮）")
            await self._drop_caption()
            return
        verdict, detail = self.barge.classify(norm, lane=LANE_IDLE)
        if verdict is not Verdict.REAL:
            _log(f"[session] idle 闸拦截（整句）verdict={verdict.value} "
                 f"detail={detail} text={norm!r}")
            await self._drop_caption()
            return
        _log(f"[session] idle 开轮（整句）verdict=real detail={detail} text={norm!r}")
        await self.start_turn(pcm_bytes, text=text)

    async def _slow_transcribe(self, pcm: bytes) -> str:
        """流式不可用时的整句兜底转写（失败一律空串，不外抛）。"""
        try:
            return await self.asr.transcribe(pcm)
        except Exception as e:
            _log(f"[session] 整句转写失败: {type(e).__name__}: {e}")
            return ""

    async def _barge_judge(self, text: str, *, voice_ms: int | None = None,
                           pcm: bytes | None = None):
        """出声期收句（流式路径）：命中即接管；未命中按附和/噪声丢弃（第三态已删）。"""
        norm = "".join((text or "").split())
        verdict = self._barge_decide(norm, lane="final", voice_ms=voice_ms)
        if not verdict:
            v, why = self.barge.classify(
                norm, lane=LANE_BARGE,
                voice_ms=self._voice_ms() if voice_ms is None else voice_ms)
            _log(f"[session] barge 收句忽略 verdict={v.value} detail={why} text={norm!r}")
            await self._drop_caption()
            return
        kind, detail = verdict
        _log(f"[session] barge 收句命中 kind={kind} detail={detail} text={norm!r}")
        await self.interrupt(source=f"{kind}:{detail}")
        if kind == "keyword":
            rest = self._strip_keywords(text, [detail])
            if not rest:
                await self._publish_final(text)
                return
            await self.start_turn(pcm, text=rest)
            return
        await self.start_turn(pcm, text=text)   # 命中即接管：不必让用户重复一遍

    async def _keyword_barge(self, pcm: bytes):
        """AI 出声期收到的整句（无流式）：命中即接管；未命中丢弃（咳嗽/回声/附和）。
        代价 = 打断延迟到整句判停 + 一次 ASR（约 1.5s），换判定确定性。"""
        if len(pcm) < self.barge.min_pcm_bytes():
            return  # 太短：咳嗽/关门声，连 ASR 都不跑
        try:
            text = await self.asr.transcribe(pcm)  # 不做复读去重（独立判定）
        except Exception as e:
            _log(f"[session] barge 候选转写失败: {type(e).__name__}: {e}")
            return
        norm = "".join((text or "").split())
        verdict = self._barge_decide(norm, lane="slow", voice_ms=self._voice_ms(pcm))
        if not verdict:
            v, why = self.barge.classify(norm, lane=LANE_BARGE,
                                         voice_ms=self._voice_ms(pcm))
            _log(f"[session] barge 整句忽略 verdict={v.value} detail={why} text={norm!r}")
            return
        kind, detail = verdict
        _log(f"[session] barge 整句命中 kind={kind} detail={detail} text={norm!r}")
        await self.interrupt(source=f"{kind}:{detail}")
        if kind == "keyword":
            rest = self._strip_keywords(text, [detail])
            if rest:
                await self.start_turn(pcm, text=rest)
            return
        await self.start_turn(pcm, text=text)   # 命中即接管：不必让用户重复一遍

    # ---------------------------------------------------------------- 二期-2 播完还原
    @property
    def speaking(self) -> bool:
        return self._speaking

    @speaking.setter
    def speaking(self, value: bool) -> None:
        """出声状态唯一入口：顺带把「AI 是否在放音」告诉 VAD（二期-2 播完还原）。

        VAD 是插拔 provider，`set_playback` 属可选钩子：没有就整段跳过，不报错。
        """
        value = bool(value)
        if value == self._speaking:
            return
        self._speaking = value
        hook = getattr(self.vad, "set_playback", None)
        if hook is not None:
            hook(value)

    # ---------------------------------------------------------------- 二期-4 暂停/恢复
    def _pause_degraded(self) -> bool:
        """抖动保护：窗口内 resume 达上限 → 本轮人声不再暂停，直接按打断处理。"""
        now = time.monotonic()
        self._resume_marks = [t for t in self._resume_marks
                              if now - t < PAUSE_JITTER_WINDOW_S]
        return len(self._resume_marks) >= PAUSE_JITTER_MAX_RESUMES

    def _cancel_pause(self, reason: str) -> None:
        """撤掉暂停态与裁决窗（打断/收尾/断连时用）。幂等。"""
        task, self._pause_task = self._pause_task, None
        if task is not None and task is not asyncio.current_task():
            task.cancel()
        if self.paused:
            _log(f"[session] pause cancel gen={self.gen} reason={reason}")
        self.paused = False
        self._pause_started = None

    async def _pause_for_barge(self):
        """出声期一听到人声：先让客户端闭嘴（缓冲保留），生成不动。"""
        if self.paused or not self.speaking or self.stream is None:
            return
        self.paused = True
        self._pause_started = time.monotonic()
        # 暂停期间客户端不会回报 playback_done：撤掉兜底 timer，恢复时再 arm，免被提前收尾。
        self._cancel_playback_timer("pause")
        try:
            await self.hold("barge")
        except Exception:
            # 发不出去（多半连接已断）：绝不能把 paused 留在 True，否则本轮永久静音。
            self._cancel_pause("send_fail")
            raise
        _log(f"[session] pause gen={self.gen} window_ms={self.false_interruption_ms} "
             f"partial={self._partial_text!r}")
        self._pause_task = asyncio.create_task(self._pause_window(self.gen))

    async def _pause_window(self, gen: int):
        """裁决窗（I4）：到点看有没有转写——有实义内容即真打断，没有就恢复播放。

        判据是「有没有转写」，不是「够不够长」：窗口本身已经是 1.5s 的确认期。
        """
        try:
            await asyncio.sleep(max(0.0, self.false_interruption_ms / 1000.0))
        except asyncio.CancelledError:
            return
        try:
            self._pause_task = None
            if gen != self.gen or not self.paused:
                return
            norm = "".join((self._partial_text or "").split())
            # 裁决窗的语义是「有没有实义转写」，不重复时长闸：把 voice_ms 抬到门槛，
            # 让统一闸只看回声/附和/字数（与改造前一致）。
            verdict = self._barge_decide(
                norm, lane=LANE_BARGE,
                voice_ms=max(self.barge.min_voice_ms, self._voice_ms())) if norm else None
            if verdict:
                kind, detail = verdict
                _log(f"[session] pause 裁决=打断 kind={kind} detail={detail} "
                     f"text={norm!r}")
                await self.interrupt(source=f"{kind}:{detail}")
                return
            await self._resume_playback(reason="window")
        except asyncio.CancelledError:
            raise
        except Exception as e:      # 裁决/发送异常绝不能让 paused 卡死（客户端永久静音）
            _log(f"[session] pause 裁决窗异常，撤销暂停: {type(e).__name__}: {e}")
            # A3（2026-11-13）：撤销暂停必须补发 resume —— 只清服务端 paused 不发帧，
            # 客户端会一直冻在暂停态。发送再失败才退化为静默撤销。
            try:
                await self._resume_playback(reason="window_error")
            except Exception as e2:
                _log(f"[session] pause 撤销时 resume 也发不出: {type(e2).__name__}: {e2}")
                self._cancel_pause("window_error")

    async def _resume_playback(self, *, reason: str):
        """误判：恢复播放（客户端从缓冲断点接着播）。

        不以 `self.paused` 为门槛：状态机里 HOLD 才是「客户端冻着」的真源，
        重复调用由 `resume()` 幂等拦掉（只清 paused 不发帧会让客户端永久静音）。
        """
        was_paused = self.paused
        self.paused = False
        held_s = 0.0 if self._pause_started is None else time.monotonic() - self._pause_started
        self._pause_started = None
        if was_paused:
            now = time.monotonic()
            self._resume_marks = [t for t in self._resume_marks
                                  if now - t < PAUSE_JITTER_WINDOW_S]
            self._resume_marks.append(now)
        resumed = await self.resume(reason)
        _log(f"[session] resume gen={self.gen} reason={reason} sent={resumed} "
             f"held_ms={int(held_s * 1000)} partial={self._partial_text!r}")

    # 出声期（notify_turn_final / finish_turn_audio / _playback_cap / finish_playback）
    # 在 playback.py（PlaybackMixin），本类直接继承，调用点与语义不变。
    # ---------------------------------------------------------------- 误打断续播
    def _cancel_resume_timer(self, reason: str) -> None:
        """撤掉续播定时器（有新语音 / 新音频 / 再次打断 / 关闭时）。幂等。"""
        task, self._resume_task = self._resume_task, None
        if task is None or task is asyncio.current_task():
            return
        task.cancel()
        _log(f"[session] resume 取消 gen={self.gen} reason={reason}")

    def _arm_resume_timer(self, gen: int) -> None:
        """按声音判定的打断后，起一个静默确认窗：到点仍没新语音就续播。"""
        self._cancel_resume_timer("rearm")
        if self.resume_after_cut_ms <= 0:
            return
        self._resume_task = asyncio.create_task(self._resume_after_cut(gen))

    async def _resume_after_cut(self, gen: int) -> None:
        """静默确认到期：取消没出音频的新轮，让客户端从断点接着播。

        只在 `kind=voice` 的打断上启用（关键词打断 = 用户明确让停，永不续播）。
        """
        try:
            await asyncio.sleep(self.resume_after_cut_ms / 1000.0)
        except asyncio.CancelledError:
            return
        self._resume_task = None
        if gen != self.gen:
            _log(f"[session] resume=off reason=stale gen={gen} now={self.gen}")
            return
        if self._turn_active():
            # 用户已经给了新内容并开了新一轮：这是真打断，旧音频不再续播，
            # 更不能取消新轮（2026-11-14 空回答根因）。
            _log(f"[session] resume=off reason=new_turn gen={gen}")
            return
        if bool(self._spoken) or self._turn_audio_s > 0:
            _log(f"[session] resume=off reason=audio gen={gen}")
            return
        if self.turn is not None and not self.turn.done():
            self.turn.cancel()
            self.turn = None
        self.speaking = False
        self.playback_pending = False
        try:
            sent = await self.resume("auto")
            # sent=False = 状态机不在 HOLD（根本没冻住），真机上等于「没有可续播的音频」。
            _log(f"[session] resume=auto reason=silence gen={gen} sent={sent}")
        except Exception as e:
            _log(f"[session] resume=auto 发送失败 gen={gen}: {type(e).__name__}: {e}")
        await self.send_state(st.LISTENING)

    async def interrupt(self, source: str):
        """幂等：无在途轮（没说话也没 turn）直接忽略，不重复发 interrupt。

        **两件事必须分开（2026-11-14，对齐 LiveKit / OpenAI Realtime）**：
        - 「抢占在途轮」= 用户改口/追问，上一轮还没出声 → 只取消生成、换 gen，
          没有音频可停，**不许**进入「保留队列 + 2s 续播」流程；
        - 「打断出声」= 上一轮真的在播 → 停播 + 截断记账 + 误打断可续播。
        思考期误走后者，会在新轮刚开始的 2s 后由续播定时器把新轮取消（实测 2026-11-14）。
        """
        if not self.speaking and not (self.turn and not self.turn.done()):
            return
        # 先把「本轮是否有音频」定格：下面 speaking 会被清掉、_spoken 会被记账清空。
        had_audio = self.speaking or self._turn_audio_s > 0
        self.gen += 1
        _log(f"[session] interrupt gen={self.gen} source={source} "
             f"phase={'speaking' if had_audio else 'thinking'}")  # 台账：打断必须可审计
        self._cancel_resume_timer("interrupt")
        self._cancel_pause("interrupt")   # 真打断：撤裁决窗，暂停态一并清掉
        self.final_gen = None          # 世代已换，旧 turn_final 作废
        if self.turn:
            self.turn.cancel()
            self.turn = None
        self.speaking = False
        self.playback_pending = False
        # I3：打断 = 停播 + 截断助手记录（只记真正说出口的整句）
        self._record_truncated_assistant()
        self._cancel_playback_timer("interrupt")   # 取消原因进日志（出声期决策可审计）
        self.seq += 1
        # 按声音判定的打断：让客户端保留未播队列，2s 静默后自动续播；
        # 关键词打断 / 手动 / 重置 / **思考期抢占** 一律丢弃队列（retain_ms=0）。
        retain_ms = self.resume_retain_ms if (
            had_audio and source.startswith("voice:")
            and self.resume_after_cut_ms > 0) else 0
        # 被打断的那一轮已经进了服务端会话（问题 + 半截回答），下一轮会接着它说。
        # 这里记一条**一次性**提示，下一轮以 turn_note（请求级 instructions，不进
        # conversation / 不落历史）声明「上一轮作废」——把收口留在本仓，不动 Gateway。
        # retain_ms>0 = 误打断待续播，不记（真要驳回了，新一轮自己的 interrupt 会再记）。
        if retain_ms == 0:
            self._abandon_note = (
                "（上一轮助手输出已被用户打断：不要补答、不要续写上一轮；"
                "只回答本轮用户内容。）")
        await self.confirm_cut(source, retain_ms=retain_ms)
        if retain_ms > 0:
            self._arm_resume_timer(self.gen)
        await self.send_state(st.LISTENING)

    async def start_turn(self, pcm: bytes, text: str | None = None,
                         meta: dict | None = None):
        """语音轮：pcm 整句转写，或 text=边说边识别已拿到的文本（两者都过 ASR 闸）。

        `meta` = 流式识别收尾带回的情绪等旁路标签（情绪只作当轮语气提示，不改判定）；
        整句路径给 None，由 TurnRunner 自己从 ASR 取。
        打字走 `start_typed_turn` —— 两条入口分开，打字路径在结构上就够不到 ASR 幻觉闸。
        """
        await self._arm_turn()
        self.turn = asyncio.create_task(
            TurnRunner(self).run(pcm, self.gen, text=text, meta=meta))

    async def start_typed_turn(self, text: str):
        """打字轮：与语音共用下游流水线，但**不进** ASR 闸（见 `TurnRunner.run_typed`）。"""
        await self._arm_turn()
        self.turn = asyncio.create_task(TurnRunner(self).run_typed(text, self.gen))

    async def _arm_turn(self):
        self._touch_activity(force=True)   # 真人起的一轮：提醒台词期间也算活动
        # 新整句抢占旧轮。自身例外：从 turn 异常收尾里消费挂起句时，`self.turn` 就是
        # 当前 task，取消它 = 把自己干掉（评审 Important 3 的回归场景）。
        if (self.turn and not self.turn.done()
                and self.turn is not asyncio.current_task()):
            await self.interrupt(source="vad")
        # 新轮开始 = 用户已经给了新内容，上一轮「误打断续播」的窗口就此作废。
        # 必须放在 interrupt 之后：打断会 arm 定时器，若新轮先起、定时器后到点，
        # `_resume_after_cut` 会把刚起的这一轮 cancel 掉（2026-11-14 实测空回答）。
        self._cancel_resume_timer("new_turn")
        # 新一轮：作废旧轮定界标记（防旧 gen 的 turn_final 放行新轮的误报）
        self.final_gen = None
        # 本句关键词消费记录生命周期 = 一句话（正常在收句时 take_hits 清零）；这里兜底清一次，
        # 防止打断后没走收句（reset/打字抢占）时把旧关键词剥到下一句开头。
        self.barge.hits = []
        # 新一轮开始：上一轮「已下发句」记账作废（只服务本轮截断记账）。
        self._spoken = []
        self._turn_audio_s = 0.0

    def _note_spoken(self, sent: str) -> None:
        """记一句**已完整下发音频**的 TTS 文本（截断记账基准）。"""
        if sent:
            self._spoken.append(sent)

    def _record_truncated_assistant(self) -> None:
        """I3：把已完整下发的整句写进 history（整句近似，不做字符级截断）。

        现状 `turn.cancel()` 会让被打断那半个回答**一字不入史**，用户下一句「不对」
        在上下文里没有指代对象。只记真正播出去的整句：正在合成、没下发的半截不入。
        """
        spoken = "".join(self._spoken).strip()
        self._spoken = []
        if not spoken:
            return
        self.history.append({"role": "assistant", "content": spoken})
        self.trim_history()
        _log(f"[session] 打断记账：已播 {len(spoken)} 字入历史")

    async def close(self):
        self._stop_idle()
        self._cancel_resume_timer("close")
        self.gen += 1
        self._cancel_pause("close")
        if self.stream is not None:
            await self._abort_stream()
        self._cancel_playback_timer("close")
        warmups = list(self._warmup_tasks)
        for task in warmups:
            task.cancel()
        if warmups:
            await asyncio.gather(*warmups, return_exceptions=True)
        if self.turn:
            self.turn.cancel()
            # 用 wait 收子任务：不会把「子任务被取消」误当成本协程的取消而吞掉；
            # 若 close 自身被 cancel，CancelledError 由 wait 直接上抛（不吞自身取消）。
            await asyncio.wait({self.turn})
            self.turn = None
