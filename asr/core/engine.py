"""asr 引擎：provider 装配（importlib 延迟加载）+ warmup + 过滤链。

**流式路裁决**交给策略层（common/stream_policy.py）：「provider 会不会流式」是能力，
「要不要用流式」是 config 策略（`stream: auto/on/off`，auto = 支持就用）。
"""
from __future__ import annotations

import asyncio
import importlib
import importlib.util
from pathlib import Path

from . import filters, hotwords

# 跨域共享策略（叶子模块，不反向依赖任何域）
from common.stream_policy import describe_capability, resolve_stream

SAMPLE_RATE = 16000

#: 老硬编码表：仅兼容历史命名（模块名 != provider 名）。
#: 新 provider 不需要登记 —— `_resolve_module()` 按 providers/ 目录自动发现。
TYPE_MODULES = {
    "faster-whisper": "faster_whisper_impl",
    "fake": "fake",
}


def _discover_provider_modules() -> dict[str, str]:
    """扫描本域 providers/ 目录：文件名即 provider 名（兼容连字符/下划线两种写法）。"""
    out: dict[str, str] = {}
    pdir = Path(__file__).resolve().parents[1] / "providers"
    if not pdir.is_dir():
        return out
    for f in pdir.glob("*.py"):
        stem = f.stem
        if stem.startswith("_") or stem == "__init__":
            continue
        out.setdefault(stem, stem)
        out.setdefault(stem.replace("_", "-"), stem)
    return out


def _resolve_module(name: str) -> str | None:
    """provider 名 → 模块名。先查老表（历史命名），再查目录发现。

    历史约定：模块名是 `<provider 名>.replace('-','_') + '_impl'`。
    所以除了目录里的字面名，还要试 `<name>_impl`。
    """
    if name in TYPE_MODULES:
        return TYPE_MODULES[name]
    discovered = _discover_provider_modules()
    for key in (name, name.replace("-", "_"), name.replace("-", "_") + "_impl"):
        if key in discovered:
            return discovered[key]
    return None


def missing_requirements(name: str) -> list[str]:
    """provider 声明的第三方依赖里，**当前解释器**缺哪些（启动体检用）。

    `REQUIRES` 是 provider 模块的模块级常量（如 sensevoice → `("sherpa_onnx",)`）。
    只做 `find_spec`，**不 import** 真实依赖——本地模型库都很大，体检不该把它们拉起来。
    provider 没声明 / 找不到实现模块 → 空列表（缺实现另有装配期 fail-closed）。

    存在理由（2026-11-11 事故）：服务被用「没装依赖的 python」起过，默认档正常，
    用户在手机上切到 SenseVoice 时才失败，症状是 `asr:failed` + 说话没人听。
    """
    module = _resolve_module(name)
    if module is None:
        return []
    mod = importlib.import_module(f".providers.{module}",
                                  __package__.rsplit(".", 1)[0])
    missing: list[str] = []
    for dep in getattr(mod, "REQUIRES", ()):
        try:
            found = importlib.util.find_spec(dep) is not None
        except (ImportError, ValueError):
            found = False
        if not found:
            missing.append(dep)
    return missing


def import_requirements(name: str) -> tuple[list[str], str | None]:
    """真实 import 一遍 provider 的 `REQUIRES`（比 `find_spec` 严一档）。

    2026-11-12 事故：`find_spec` 只能证明「包在磁盘上」，证明不了「这个解释器能加载它」。
    `sherpa_onnx` 的 `_sherpa_onnx.pyd` 在服务进程里报
    `ImportError: DLL load failed ... %1 不是有效的 Win32 应用程序`，
    而启动体检全绿——用户在手机上切档才发现「说话没人听」。

    返回 (加载失败的依赖名, 根因文本)。空列表 = 都能加载。
    """
    module = _resolve_module(name)
    if module is None:
        return [], None
    mod = importlib.import_module(f".providers.{module}",
                                  __package__.rsplit(".", 1)[0])
    failed: list[str] = []
    reason: str | None = None
    for dep in getattr(mod, "REQUIRES", ()):
        try:
            importlib.import_module(dep)
        except Exception as e:  # noqa: BLE001 体检只要结论，不区分异常类型
            failed.append(dep)
            cause = e.__cause__
            reason = f"{type(e).__name__}: {e}"
            if cause is not None:
                reason += f" ← {type(cause).__name__}: {cause}"
    return failed, reason


class AsrNotReady(RuntimeError):
    """warming/failed 期间调 transcribe 抛出；session 转成 warming 事件。"""


class AsrEngine:
    def __init__(self, cfg: dict):
        """cfg = 整个 asr 段（provider 指针 + providers 注册表 + warmup_on_boot）。"""
        self.cfg = cfg
        name = cfg.get("provider")
        table = cfg.get("providers") or {}
        if name not in table:
            raise ValueError(f"asr.provider 指向 {name!r}，providers 中没有该项")
        entry = table[name] or {}
        if entry.get("enabled", True) is False:
            raise ValueError(f"asr provider {name!r} 未启用（enabled: false）")
        module = _resolve_module(name)
        if module is None:
            raise ValueError(
                f"asr provider {name!r} 无实现模块"
                f"（providers/ 里没有 {name.replace('-', '_')}.py，也没在 TYPE_MODULES 登记）")
        mod = importlib.import_module(f".providers.{module}",
                                      __package__.rsplit(".", 1)[0])
        self.provider = mod.create(entry)
        self.provider_name = name
        self._entry = entry
        self._min_audio_s = float(entry.get("min_audio_s", 0.2))
        self._min_chars = int(entry.get("min_chars", 1))
        self._min_logprob = entry.get("min_avg_logprob")  # None = 置信度闸关闭
        # 受控上下文偏置（P1）：拼 prompt 的规则在这，历史由 session 传入
        bias = cfg.get("context_bias") or {}
        self.bias_cfg = {
            "enabled": bool(bias.get("enabled", False)),
            "max_msgs": int(bias.get("max_msgs", 4)),
            "max_chars": int(bias.get("max_chars", 200)),
            # 热词表（2026-11-16）：可开关、词源可插拔。
            # `hotwords` = 手填（优先级最高），`word_dir` = 预制词表目录（默认 asr/hotwords/）。
            "words_enabled": bool(bias.get("words_enabled", True)),
            "hotwords": [str(w) for w in (bias.get("hotwords") or []) if str(w).strip()],
            "word_dir": bias.get("word_dir"),
            "context_max_chars": int(bias.get("context_max_chars", 100)),
        }
        # 注意：去重闸是「会话级」状态（连说两遍同一句话是合法输入，
        # 只有同一会话内的连续复读才疑似 whisper 静音幻觉），引擎本身无状态。
        self._warmup_task: asyncio.Task | None = None
        # 装配期裁决一次（能力 × 策略）；热路径不再判断
        self._resolution = self._resolve_stream()

    def state(self) -> str:
        return self.provider.state()

    async def warmup(self) -> None:
        """幂等；后台任务安全重复调。"""
        if self._warmup_task is None or self._warmup_task.done() and self.state() == "failed":
            self._warmup_task = asyncio.create_task(asyncio.to_thread(self.provider.warmup_sync))
        await asyncio.shield(self._warmup_task)

    def build_bias_prompt(self, history: list[dict]) -> str | None:
        """最近若干轮历史 + 专名词表拼 initial_prompt（受控偏置）；关闸或空史 → None。

        词表排在历史前面（专名比对话内容更值钱，预算不够时先保它）；
        词表来源与格式细节在 `asr/core/hotwords.py`，这里只决定"拼什么"。
        """
        if not self.bias_cfg["enabled"] or not history:
            return None
        words = hotwords.to_prompt_words(self._word_list(), self.bias_cfg["max_chars"])
        room = self.bias_cfg["max_chars"] - (len(words) + 1 if words else 0)
        msgs = history[-self.bias_cfg["max_msgs"]:]
        hist = "。".join(m.get("content", "") for m in msgs if m.get("content"))
        hist = hist[-room:] if room > 0 else ""
        if words and hist:
            return f"{words}。{hist}"
        return hist or words or None

    def _word_list(self) -> list[str]:
        """当前生效的词表：手填在前、预制文件在后；子开关关掉 → 空。"""
        if not self.bias_cfg["words_enabled"]:
            return []
        word_dir = self.bias_cfg["word_dir"]
        files = hotwords.load_dir(Path(word_dir) if word_dir else None)
        return hotwords.merge(self.bias_cfg["hotwords"], files)

    def build_corpus_context(self) -> str | None:
        """火山 `corpus.context` 直传热词（JSON 字符串）；关闸 / 没词 → None。

        格式与两个实测约束见 `hotwords.to_volc_context`：必须放 `request.corpus`，
        且必须是转义 JSON 字符串（纯文本 → internal error，顶层 `corpus` → 静默忽略）。
        """
        if not self.bias_cfg["enabled"]:
            return None
        return hotwords.to_volc_context(self._word_list(),
                                        self.bias_cfg["context_max_chars"])

    # ------------------------------------------------------------ 流式识别（可选能力）
    def _resolve_stream(self):
        """active provider 能力 × config 策略 → 裁决（只认 active，不借别的 provider）。"""
        return resolve_stream(self._entry, self.provider,
                              label=f"asr:{self.provider_name}")

    @property
    def stream_resolution(self):
        """装配期裁决（`use_stream` / `capability` / `policy` / `reason` / `mismatch`）。"""
        return self._resolution

    def can_stream(self) -> bool:
        """**要不要走流式**（裁决结果，不是能力）。现代码请读 `stream_resolution`。"""
        return self._resolution.use_stream

    def capability_status(self) -> dict:
        """health 用：provider 能力声明 + 裁决结果（不含 key）。"""
        return {
            "provider": self.provider_name,
            "state": self.state(),
            **(describe_capability(self.provider)),
            "stream": self._resolution.as_dict(),
        }

    async def open_stream(self, context: str | None = None):
        """开流式识别；`context` = 专名偏置（corpus.context）。

        只传给**声明了 `CONTEXT` 能力**的 provider：没声明的环按老签名调用，
        绝不因为多塞一个 kw 被判失败（与 TTS 的 SECTION 同一条纪律）。
        """
        if context and getattr(self.provider, "CONTEXT", False):
            return await self.provider.open_stream(context=context)
        return await self.provider.open_stream()

    async def feed_stream(self, handle, pcm: bytes):
        await self.provider.feed_stream(handle, pcm)

    async def drain_stream(self, handle) -> str:
        return await self.provider.drain_stream(handle)

    async def finish_stream(self, handle) -> str:
        """收尾拿最终文本（含标点）；内部已完成流关闭。"""
        return (await self.finish_stream_with_meta(handle))[0]

    async def finish_stream_with_meta(self, handle) -> tuple[str, dict | None]:
        """收尾 → (最终文本, 元信息)。元信息 = ASR 模型自带的情绪等旁路标签。

        **加法接口**：provider 没实现 `finish_stream_with_meta` 时退回老 `finish_stream`
        （meta=None），调用方行为不变。文本仍过同一道文本闸，不额外发请求、不额外等待。
        """
        if hasattr(self.provider, "finish_stream_with_meta"):
            text, meta = await self.provider.finish_stream_with_meta(handle)
        else:
            text, meta = await self.provider.finish_stream(handle), None
        return self._filter(text, None), meta

    async def abort_stream(self, handle):
        await self.provider.abort_stream(handle)

    def _filter(self, text: str, last_text: str | None = None) -> str:
        return filters.apply_filters(
            text, audio_s=99, min_audio_s=0, min_chars=self._min_chars,
            last_text=last_text, logprob=None, min_logprob=None)

    def filter_text(self, text: str, *, source: filters.TextSource,
                    last_text: str | None = None) -> str:
        """文本闸的**唯一**入口。`source` 必填且无缺省：新增调用点必须自报来源，
        漏写直接 TypeError —— 打字文本不会再稀里糊涂进 ASR 幻觉闸（2026-11-05 缺陷）。

        - `source=ASR`：时长闸已由音频侧保证，这里过文本/置信度/字数/复读去重；
        - `source=TYPED`：人打的字，只去首尾空白（非空与长度上限在 session 入口校验）。
        """
        if source == filters.TextSource.TYPED:
            return (text or "").strip()
        return self._filter(text, last_text)

    async def transcribe(self, pcm: bytes, last_text: str | None = None,
                         prompt: str | None = None) -> str:
        """空串 = 无效句（含被过滤）；warming 中抛 AsrNotReady。

        last_text：调用方（session）持有的本会话上一条转写，用于复读去重；
        不传则不做去重——引擎不跨调用记状态。
        """
        text, _meta = await self.transcribe_with_meta(pcm, last_text=last_text, prompt=prompt)
        return text

    async def transcribe_with_meta(self, pcm: bytes, last_text: str | None = None,
                                   prompt: str | None = None) -> tuple[str, dict | None]:
        """与 `transcribe` 同一路径，额外带回模型自带的元信息（情绪 / 音频事件）。

        元信息只是旁路：不参与过滤、门控、日志以外的任何判定；provider 不支持时给 None。
        不走流式、不加网络请求、不多等一次模型——仍旧一次解码。
        """
        if self.state() != "ready":
            raise AsrNotReady(f"asr state={self.state()}")
        logprob = None
        meta = None
        if hasattr(self.provider, "transcribe_meta_sync"):
            raw, logprob, meta = await asyncio.to_thread(
                self.provider.transcribe_meta_sync, pcm, prompt=prompt)
        elif hasattr(self.provider, "transcribe_detail_sync"):
            raw, logprob = await asyncio.to_thread(
                self.provider.transcribe_detail_sync, pcm, prompt=prompt)
        else:
            raw = await asyncio.to_thread(self.provider.transcribe_sync, pcm)
        audio_s = len(pcm) / 2 / SAMPLE_RATE
        text = filters.apply_filters(
            raw, audio_s=audio_s, min_audio_s=self._min_audio_s,
            min_chars=self._min_chars,
            last_text=last_text, logprob=logprob, min_logprob=self._min_logprob)
        return text, meta

    async def close(self) -> None:
        """释放 provider 持有的 HTTP/WS 会话（进程退出时调用；幂等）。"""
        close = getattr(self.provider, "aclose", None) or getattr(self.provider, "close", None)
        if close is not None:
            await close()
