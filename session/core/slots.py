"""档位的统一入口（注册式）+ 装配失败时的「失败桩」。

**所有「槽位 → 实例」的取用都走 `SlotRegistry.get()`**（session 里不许再有
try/except 换档）。槽位在这里注册三件东西：默认实例、解析器、失败桩。

2026-11-14 主人拍板：用户选的 ASR / TTS / LLM 档可能是有额度或付费的一档，
服务端自动回落默认档 = 替用户花钱、替用户做选择。所以装配失败时**不切档**：
统一入口返回失败桩（听不见 / 说不出 / 不回话），并登记一条失败，由会话层
下发 `error(code=asr|tts|llm)`，客户端弹窗请用户手动去设置里切。

**以后要做「切换档 / 失败档兜底」时，只改本文件**（在 `SlotRegistry.get()` 的
except 里先尝试备用档，再落失败桩），session 各调用点与客户端都不用动。

桩的纪律：
 - **不许冒充可用**：`state()` / `can_stream()` 如实报失败，不偷默认档。
 - **不许炸会话**：语音轮抛 `AsrNotReady`（走既有 warming 分支），合成返回空，
   大脑流抛错（走既有 turn 异常分支），本轮照常收尾。
"""
from __future__ import annotations

from typing import Any, Callable

from asr.bff import AsrNotReady, TextSource

from .log import _log

#: 客户端弹窗文案的固定尾巴（与预热失败 `_report_asr_failed` 同一口径）。
NO_AUTO_SWITCH = "；不会自动切换，请在设置里改选其它档"


def reason_of(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"


# ------------------------------------------------------------------ 统一入口
def factory_of(svc, attr: str, label: str) -> Callable[[str], Any]:
    """`services.<attr>(name)` 的延迟包装（每次调用现取属性，测试可后置注入）。"""
    def make(name: str):
        factory = getattr(svc, attr, None)
        if factory is None:
            raise RuntimeError(f"services 不支持 {label} 槽")
        return factory(name)
    return make


def cached_factory_of(svc, create_attr: str, cache_attr: str,
                      label: str) -> Callable[[str], Any]:
    """同上，但按档名缓存到 `services.<cache_attr>`（同档多连接复用一份实例）。"""
    def make(name: str):
        create = getattr(svc, create_attr, None)
        cache = getattr(svc, cache_attr, None)
        if create is None or cache is None:
            raise RuntimeError(f"services 不支持 {label} 槽")
        eng = cache.get(name)
        if eng is None:
            eng = create(name)
            cache[name] = eng
        return eng
    return make


class _Slot:
    __slots__ = ("default", "resolve", "on_fail")

    def __init__(self, default: Callable[[], Any], resolve: Callable[[str], Any],
                 on_fail: Callable[[str, BaseException], Any]):
        self.default = default
        self.resolve = resolve
        self.on_fail = on_fail


class SlotRegistry:
    """档位解析的唯一入口：注册一次，之后所有「槽位 + 档名」都从这里进出。

    - `name` 为空 → 该槽默认实例（`default` 延迟取，config 缺省，行为零变化）；
    - 解析成功 → 真引擎；
    - 解析失败 → 失败桩（同会话内不重复重试），并登记 `(槽位, 档名, 原因)`。
    """

    def __init__(self) -> None:
        self._slots: dict[str, _Slot] = {}
        self._stubs: dict[tuple[str, str], Any] = {}
        #: 本轮握手装配失败的档：`(槽位, 档名, 原因)`，由 on_hello 统一上报。
        self.failures: list[tuple[str, str, str]] = []

    def register(self, slot: str, *, default: Callable[[], Any],
                 resolve: Callable[[str], Any],
                 on_fail: Callable[[str, BaseException], Any]) -> None:
        self._slots[slot] = _Slot(default, resolve, on_fail)

    def reset(self) -> None:
        """新一轮握手：清失败登记与失败桩（重连可能已改好配置，要重新裁决）。"""
        self._stubs.clear()
        self.failures.clear()

    def failed(self, slot: str, name: str | None) -> bool:
        """该档这次是不是失败桩（会话层用它跳过预热等「真引擎才有」的动作）。"""
        return (slot, name) in self._stubs

    def get(self, slot: str, name: str | None) -> Any:
        s = self._slots.get(slot)
        if s is None:
            raise KeyError(f"未注册的槽位: {slot}")
        if not name:
            return s.default()
        key = (slot, name)
        if key in self._stubs:
            return self._stubs[key]
        try:
            return s.resolve(name)
        except Exception as e:
            # 将来做「失败档兜底 / 切换档」就在这一行之前插备用链；其余调用点不动。
            stub = s.on_fail(name, e)
            self._stubs[key] = stub
            self.failures.append((slot, name, reason_of(e)))
            _log(f"[session] {slot} 档 {name} 装配失败，保持用户选择，不自动切换: "
                 f"{type(e).__name__}: {e}")
            return stub


# ------------------------------------------------------------------ 失败桩
class _ProviderMeta:
    """ASR 桩的 provider 替身：只承载 session 会读的经验值（失败不提示等待）。"""

    WARM_ETA_MS = 0


class FailedAsr:
    """被选中但装配失败的「听」档：state=failed，识别一律拒绝。"""

    def __init__(self, name: str, exc: BaseException):
        self.provider_name = name
        self.provider = _ProviderMeta()
        self.reason = reason_of(exc)

    def state(self) -> str:
        return "failed"

    def can_stream(self) -> bool:
        return False

    def build_bias_prompt(self, history) -> None:
        return None

    async def transcribe(self, pcm, last_text: str | None = None,
                         prompt: str | None = None) -> str:
        raise AsrNotReady(f"asr 档 {self.provider_name} 装配失败（{self.reason}）")

    async def transcribe_with_meta(self, pcm, last_text: str | None = None,
                                   prompt: str | None = None):
        raise AsrNotReady(f"asr 档 {self.provider_name} 装配失败（{self.reason}）")

    def filter_text(self, text: str, *, source: TextSource,
                    last_text: str | None = None) -> str:
        """打字输入与「听」档无关：只去首尾空白（与 AsrEngine 的 TYPED 分支一致）。

        语音来源在 `transcribe*` 就已拒绝，走到这里只可能是打字/流式收尾的误用，
        同样不给内容（宁可丢这句，也不冒充识别结果）。
        """
        if source == TextSource.TYPED:
            return (text or "").strip()
        return ""


class FailedTts:
    """被选中但装配失败的「说」档：合成恒为空（本句静音），不落回默认档。"""

    def __init__(self, name: str, exc: BaseException):
        self.active_name = name
        self.reason = reason_of(exc)

    def can_stream(self) -> bool:
        return False

    def chain_status(self) -> dict:
        return {"active": self.active_name, "chain": [], "failed": self.reason}

    async def synthesize(self, text: str, emotion: str | None = None) -> bytes | None:
        return None


class _NullSplitter:
    """失败桩的切句替身：大脑不会产出任何文本，这里只需接口可用。"""

    def feed(self, text: str) -> list[str]:
        return [text] if text else []

    def final(self) -> list[str]:
        return []


class FailedLlm:
    """被选中但装配失败的「大脑」档：调用即抛错，不落回默认档。"""

    def __init__(self, name: str, exc: BaseException):
        self.provider_name = name
        self.model = None
        # 与 LlmEngine 缺省一致：读侧（restore/trim）只拿它做截尾，不参与生成。
        self.history_turns = 20
        self.reason = reason_of(exc)

    def make_splitter(self, sentence_cfg: dict | None = None) -> _NullSplitter:
        return _NullSplitter()

    async def stream_turn(self, text: str, history: list[dict],
                          conversation_id: str | None,
                          utt: str | None = None,
                          turn_note: str | None = None):
        raise RuntimeError(f"大脑档 {self.provider_name} 装配失败（{self.reason}）")
        yield ""  # noqa: unreachable —— 仅用于保持 async generator 签名
