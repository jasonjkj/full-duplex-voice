"""llm 引擎：provider 注册表解析（fail-closed）+ persona + 分句。"""
from __future__ import annotations

import importlib
import importlib.util
import inspect
import time
from typing import AsyncIterator

from ..providers.openai_chat_sse import LlmError
from .errors import ContextOverflowError
from . import persona as persona_mod
from .splitter import SentenceSplitter

LEGACY_MODULES = {"ark": "openai_chat_sse", "gateway": "openai_chat_sse"}


from common.runlog import log as _log  # 统一落点：控制台 + .local/logs/voice.log


def _resolve_module(type_name: str) -> str | None:
    """type 名 → providers/ 下的模块名；连字符/下划线互相兼容。"""
    root = __package__.rsplit(".", 1)[0]
    for cand in (type_name, type_name.replace("-", "_"), type_name.replace("_", "-")):
        name = cand.replace("-", "_")
        if importlib.util.find_spec(f"{root}.providers.{name}") is not None:
            return name
    return None


class LlmEngine:
    def __init__(self, cfg: dict):
        """cfg = 整个 llm 段（provider 指针 + providers 注册表 + persona + history_turns）。"""
        self.cfg = cfg
        name = cfg.get("provider")
        table = cfg.get("providers") or {}
        if name not in table:
            raise ValueError(f"llm.provider 指向 {name!r}，providers 中没有该项")
        entry = table[name] or {}
        if entry.get("enabled", True) is False:
            raise ValueError(f"llm provider {name!r} 未启用（enabled: false）")
        type_name = str(entry.get("type") or name)
        module = _resolve_module(type_name) or LEGACY_MODULES.get(name)
        if module is None:
            raise ValueError(f"llm provider {name!r} 无实现（type={type_name!r}，预留位或未知类型）")
        mod = importlib.import_module(f"{__package__.rsplit('.', 1)[0]}.providers.{module}")
        self.provider = mod.create(entry)
        self.provider_name = name
        self.model = getattr(self.provider, "model", "") or entry.get("model", "")
        # 档位自己声明了就用档位的（菜单里也能按连接再覆盖）；否则回落全局
        self.history_turns = int(entry.get("history_turns", cfg.get("history_turns", 20)))
        entry_state = str(entry.get("state") or "").strip()
        provider_state = getattr(self.provider, "STATE", None)
        api = str(entry.get("api") or "").strip()
        if entry_state:
            self.state = entry_state
        elif provider_state:
            self.state = provider_state
        elif api == "responses":
            self.state = "server"
        else:
            self.state = "stateless"
        entry_tools = entry.get("tools")
        self.tools = bool(entry_tools) if entry_tools is not None \
            else bool(getattr(self.provider, "TOOLS", False))

    def persona(self) -> str:
        return persona_mod.persona_text(self.cfg, self.state)

    def build_messages(self, history: list[dict],
                       turn_note: str | None = None) -> list[dict]:
        return persona_mod.build_messages(self.cfg, history, self.state, turn_note)

    def make_splitter(self, sentence_cfg: dict | None = None) -> SentenceSplitter:
        return SentenceSplitter(sentence_cfg)

    async def stream(self, messages: list[dict], **kw) -> AsyncIterator[str]:
        async for piece in self.provider.stream(messages, **kw):
            yield piece

    def _log_persona(self) -> None:
        """每轮打一行人设裁决；只打档位/profile/字数/结论，**绝不打印正文**。"""
        d = persona_mod.persona_decision(self.cfg, self.state)
        _log(f"人设注入 | 档位={self.provider_name} profile={d['profile'] or '-'} "
             f"chars={d['chars']} 注入={'是' if d['injected'] else '否'} | "
             f"结论: {d['conclusion']} | 原因: {d['reason']}")

    async def _timed(self, agen: AsyncIterator[str], utt: str | None) -> AsyncIterator[str]:
        """给一条 LLM 流打两行延迟账（首字 / 收尾），失败也记。

        「它怎么半天不说话」在体感上无法反推：不区分「模型慢」还是「上游超时」，
        只能靠这两行 —— `首字_ms` 大 = 出字慢；`chunks=0` 且无收尾 = 根本没出字。
        `utt` 与服务端 `[session] utt=...` 是同一个号，可跨域对账。
        """
        t0 = time.monotonic()
        n = 0
        first = True
        try:
            async for piece in agen:
                if first:
                    first = False
                    _log(f"[llm] 首片 utt={utt or '-'} 首字_ms="
                         f"{int((time.monotonic() - t0) * 1000)}")
                n += 1
                yield piece
        finally:
            _log(f"[llm] 收尾 utt={utt or '-'} chunks={n} "
                 f"总_ms={int((time.monotonic() - t0) * 1000)}")

    async def stream_turn(self, text: str, history: list[dict],
                          conversation_id: str | None,
                          utt: str | None = None,
                          turn_note: str | None = None) -> AsyncIterator[str]:
        """统一入口：按 STATE 决定全量注入还是服务端会话；responses 链失效时 fail-open。

        `utt` = 用户这句的逐句 ID，原样交给 provider 作为 `X-Utt-Id` 请求头透传，
        **只用于可观测/对账**，不参与任何去重或上下文裁决。
        `turn_note` = 当轮临时提示（如用户语音情绪）：stateless 档拼进本次 system 消息，
        server 档走请求级 `instructions`；两种情况都**不写进 history**，下一轮自然消失。
        """
        self._log_persona()
        note = (turn_note or "").strip()
        if note:
            _log(f"情绪提示 | 注入=是 utt={utt or '-'} 内容={note}")
        n = len(history)
        chars = sum(len(str(m.get("content") or "")) for m in history)
        sent = 0 if self.state == "server" else n
        _log(f"上下文 | 档位={self.provider_name} state={self.state} 本地={n}条 "
             f"chars={chars} 本轮注入={sent}条 utt={utt or '-'}")
        if self.state != "server":
            async for piece in self._timed(
                    self.provider.stream(self.build_messages(history, note), utt=utt), utt):
                yield piece
            return
        streamer = getattr(self.provider, "stream_responses", None)
        if streamer is None:  # 声明了 server 却没实现 → 按无状态走，不崩
            async for piece in self._timed(
                    self.provider.stream(self.build_messages(history, note), utt=utt), utt):
                yield piece
            return
        kw = {"utt": utt}
        # 老 provider 的 stream_responses 可能没有这个形参：不认就静默跳过，绝不影响本轮。
        if note and self._accepts(streamer, "turn_note"):
            kw["turn_note"] = note
        try:
            async for piece in self._timed(streamer(text, conversation_id, **kw), utt):
                yield piece
            return
        except LlmError as e:
            if not self._chain_invalid(e):
                raise
        # fail-open：用本地历史重开链（不带 conversation，不注入 system）
        # 同一句重发仍带同一个 utt —— 上游若看到两条同 id，正是「重复投递」的可观测信号。
        async for piece in self._timed(streamer(history, None, **kw), utt):
            yield piece

    @staticmethod
    def _accepts(fn, name: str) -> bool:
        """provider 方法是否收 `name` 形参（含 **kwargs）；探测失败按「不收」处理。"""
        try:
            params = inspect.signature(fn).parameters.values()
        except (TypeError, ValueError):
            return False
        return any(p.kind is p.VAR_KEYWORD or p.name == name for p in params)

    @staticmethod
    def _chain_invalid(err: Exception) -> bool:
        # 超限不是链失效：重投只会把同一份（更大）内容再打一遍，必然再失败。
        if isinstance(err, ContextOverflowError):
            return False
        status = getattr(err, "status", None)
        if isinstance(status, int):
            return status in (400, 404, 422) or "conversation" in str(err).lower()
        # 老调用方 / 测试桩只给一句话（没有 status 字段）：保留原子串兜底。
        msg = str(err)
        return any(code in msg for code in ("400", "404", "422")) \
            or "conversation" in msg.lower() or "chain" in msg.lower()

    async def close(self):
        close = getattr(self.provider, "close", None)
        if close:
            await close()
