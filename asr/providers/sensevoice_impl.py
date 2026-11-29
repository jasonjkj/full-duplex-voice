"""SenseVoice provider（A 档本地免费识别，2026-11-01 起替代 faster-whisper 做主力）。

为什么换：宿主是 Intel N100（4 核低功耗），faster-whisper small int8 实测
RTF 2.48（beam1 也有 1.82）—— 一句 4 秒的话要等 7-10 秒，免费档实际上不可用。
SenseVoiceSmall（int8 ONNX，非自回归）同一句 0.70s（RTF 0.17），自带标点，
中文准确率还更高。批处理模型，没有边说边识别能力 → 永远整句。

模型文件不进仓（.local/models/sense-voice/），缺失时预热失败并落到上一环。
"""
from __future__ import annotations

import threading
import time
from pathlib import Path

import numpy as np

SAMPLE_RATE = 16000
ROOT = Path(__file__).resolve().parents[2]

#: 第三方依赖（启动体检 `asr.core.engine.missing_requirements` 读它）：
#: 缺了不 import 报错、要等到第一次预热才炸，用户只会看到「切了档不能用」。
REQUIRES = ("sherpa_onnx",)


from common.runlog import log as _log  # 统一落点：控制台 + .local/logs/voice.log


def _path(p: str) -> str:
    """配置里的相对路径以仓库根为基准（服务从根目录启动时也一致）。"""
    path = Path(p).expanduser()
    if not path.is_absolute():
        path = ROOT / path
    return str(path)


#: 模型「没给出有效标签」的占位：SenseVoice 静音时就是 `<|EMO_UNKNOWN|>`，
#: 它不等于用户情绪，一律按「没给」处理（返回 None）。
_TAG_UNKNOWN = {"EMO_UNKNOWN", "UNKNOWN", "NONE"}


def _clean_tag(raw) -> str | None:
    """`<|HAPPY|>` → `HAPPY`；未知/空/非字符串 → None（拿不到就置空，不猜）。"""
    if not isinstance(raw, str):
        return None
    tag = raw.strip()
    if tag.startswith("<|") and tag.endswith("|>"):
        tag = tag[2:-2].strip()
    if not tag or tag.upper() in _TAG_UNKNOWN:
        return None
    return tag


def _read_result(result) -> tuple[str, dict]:
    """从识别结果取 (文本, {"emotion", "event"})。

    只读模型自带字段，不额外调模型、不发网络请求；属性缺失或取值异常一律给 None。
    """
    try:
        text = getattr(result, "text", "") or ""
        return text, {"emotion": _clean_tag(getattr(result, "emotion", None)),
                      "event": _clean_tag(getattr(result, "event", None))}
    except Exception:  # 属性可能是异常抛出的 property：旁路信息失败不影响转写
        return "", {"emotion": None, "event": None}


class SenseVoiceProvider:
    name = "sensevoice"

    #: 能力声明（框架读取）：SenseVoice 是批处理模型，必须整段音频收完才能转写。
    STREAMING = False

    #: 预热经验耗时（框架下发给客户端）：本机实测模型加载 2.6s + 热身 0.1s。
    WARM_ETA_MS = 3000

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self._rec = None
        self._state = "warming"
        self._loaded_once = False
        # N100 只有 4 核：并发进场会互相抢核（whisper 实测把单句从 10s 拖到 26-65s）。
        self._lock = threading.Lock()

    def state(self) -> str:
        return self._state

    def _load(self):
        try:
            import sherpa_onnx
        except ImportError as e:
            # 可选依赖缺失不许静默：把「缺什么、怎么装、会怎样」一次说清，
            # 上层 gateway 会把这条 RuntimeError 原样打出来（用户看得见，不是悄悄降级）。
            raise RuntimeError(
                "未安装 sherpa-onnx（可选依赖，A 档 SenseVoice 识别需要）："
                "pip install 'sherpa-onnx>=2.0.1'；"
                "本次预热失败，该档落回兜底链（见 requirements.txt 可选 extra 说明）"
            ) from e
        t = time.time()
        self._rec = sherpa_onnx.OfflineRecognizer.from_sense_voice(
            model=_path(self.cfg["model"]),
            tokens=_path(self.cfg["tokens"]),
            num_threads=int(self.cfg.get("num_threads", 4)),
            use_itn=bool(self.cfg.get("use_itn", True)),
            language=self.cfg.get("language", "zh"),
        )
        _log(f"[asr] sensevoice 模型已加载 {self.cfg['model']} 用时 {time.time() - t:.1f}s")

    def _decode(self, audio: np.ndarray):
        stream = self._rec.create_stream()
        stream.accept_waveform(SAMPLE_RATE, audio)
        self._rec.decode_stream(stream)
        return stream.result

    def warmup_sync(self):
        """同步预热（调用方负责放线程）；幂等。"""
        if self._loaded_once:
            return
        try:
            self._load()
            self._decode(np.zeros(SAMPLE_RATE // 2, dtype=np.float32))  # 0.5s 静音热身
            self._loaded_once = True
            self._state = "ready"
            _log("[asr] sensevoice 热身推理完成，asr ready")
        except Exception as e:
            self._state = "failed"
            _log(f"[asr] 预热失败: {type(e).__name__}: {e}")
            raise

    def transcribe_meta_sync(self, pcm: bytes, prompt: str | None = None
                             ) -> tuple[str, float | None, dict | None]:
        """返回 (文本, None, 元信息)。元信息 = 模型自带的情绪 / 音频事件标签。

        **加法接口**：既有 `transcribe_detail_sync` 的 (文本, avg_logprob) 契约原样保留，
        引擎按 `hasattr` 探测本方法；不支持元信息的 provider 压根没有它，调用方行为不变。
        SenseVoice 不吐 avg_logprob → 置信度闸自动关闭；prompt 不支持（收到即忽略）。
        """
        if self._state != "ready" or self._rec is None:
            raise RuntimeError("sensevoice 未 ready")
        audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        t = time.time()
        with self._lock:
            result = self._decode(audio)
        raw_text, meta = _read_result(result)
        text = (raw_text or "").strip()
        _log(f"[asr] {audio.size / SAMPLE_RATE:.1f}s -> {text!r} ({time.time() - t:.2f}s)")
        return text, None, meta

    def transcribe_detail_sync(self, pcm: bytes, prompt: str | None = None) -> tuple[str, float | None]:
        """既有契约不变：(文本, None)。元信息走 `transcribe_meta_sync`。"""
        text, logprob, _meta = self.transcribe_meta_sync(pcm, prompt=prompt)
        return text, logprob

    def transcribe_sync(self, pcm: bytes, prompt: str | None = None) -> str:
        return self.transcribe_detail_sync(pcm, prompt=prompt)[0]


def create(cfg: dict) -> SenseVoiceProvider:
    return SenseVoiceProvider(cfg)
