"""faster-whisper provider（一期现役）。

模型常驻内存一份；warmup 幂等（后台任务调）；加载后跑 0.5s 静音热身推理，
把 ctranslate2 算子/arena 热开，避免第一句真实识别吃 JIT 毛刺。
单测绝不加载本 provider 的模型（95s）。
"""
from __future__ import annotations

import threading
import time

import numpy as np

SAMPLE_RATE = 16000

#: 第三方依赖（启动体检 `asr.core.engine.missing_requirements` 读它）。
REQUIRES = ("faster_whisper",)


from common.runlog import log as _log  # 统一落点：控制台 + .local/logs/voice.log


class FasterWhisperProvider:
    name = "faster-whisper"

    #: 能力声明（框架读取）：faster-whisper 是批处理模型，必须整段音频收完才能转写，
    #: 没有边说边识别能力 → 永远整句。想换流式实现就新增 provider，
    #: 不要改这个开关（改它也变不出流式能力）。
    STREAMING = False

    #: 预热经验耗时（框架下发给客户端显示「还需约 N 秒」）。
    #: 本机实测：模型加载 2.7s + 首句热身到 ready 共约 10.6s（2026-11-12）。
    WARM_ETA_MS = 12000

    def __init__(self, cfg: dict):
        self.cfg = cfg
        self._model = None
        self._state = "warming"
        self._loaded_once = False
        # CTranslate2 的 model 实例不是并发安全的，且一台低功耗机（N100）只有 4 核：
        # 多个 transcribe 同时进场（turn 主路径 + barge 判定 + 打断重识别）会互相抢核，
        # 实测把单句从 ~10s 拖到 26-65s。串行化后排队等，但每句代价稳定。
        self._lock = threading.Lock()

    def state(self) -> str:
        return self._state

    def _load(self):
        import os  # 延迟加载：import 本身也慢
        # 国内网络直连 huggingface 常被挡（实测 502/超时）→ 走镜像端点。
        # 只 setdefault：外部已设 HF_ENDPOINT 时不覆盖。
        # 顺序要命：huggingface_hub 在 import 期就把 HF_ENDPOINT 读进常量，
        # 必须在 import faster_whisper 之前设好，否则设了个寂寞。
        endpoint = self.cfg.get("hf_endpoint")
        if endpoint:
            os.environ.setdefault("HF_ENDPOINT", str(endpoint))
        # 关掉 hf_xet 新下载后端：它绕开 HF_ENDPOINT 直连 cas-server.xethub.hf.co，
        # 国内/本机实测 401 Unauthorized → 权重永远下不下来（config/tokenizer 能下，
        # model.bin 卡住 → whisper 一直 warming → 免费档听不到任何话）。
        # 置 1 走传统 HTTP 下载，跟随 HF_ENDPOINT（镜像）走。
        os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
        from faster_whisper import WhisperModel
        t = time.time()
        self._model = WhisperModel(
            self.cfg.get("model", "small"),
            device=self.cfg.get("device", "cpu"),
            compute_type=self.cfg.get("compute_type", "int8"),
            # 模型已预下载到 HF 缓存时置 true：加载不再联网校验 revision，
            # 免得代理/镜像抖动把「免费档」拖成一直 warming（pits：免费档坏了）。
            local_files_only=bool(self.cfg.get("local_files_only", False)),
        )
        _log(f"[asr] whisper 模型已加载 model={self.cfg.get('model', 'small')}"
             f" 用时 {time.time() - t:.1f}s")

    def warmup_sync(self):
        """同步预热（调用方负责放线程）；幂等。"""
        if self._loaded_once:
            return
        try:
            self._load()
            silence = np.zeros(SAMPLE_RATE // 2, dtype=np.float32)  # 0.5s 静音热身
            segments, _ = self._model.transcribe(silence, language=self.cfg.get("language", "zh"))
            for _ in segments:
                pass
            self._loaded_once = True
            self._state = "ready"
            _log("[asr] 热身推理完成，asr ready")
        except Exception as e:
            self._state = "failed"
            _log(f"[asr] 预热失败: {type(e).__name__}: {e}")
            raise

    def transcribe_detail_sync(self, pcm: bytes, prompt: str | None = None) -> tuple[str, float | None]:
        """返回 (净文本, 置信度)。置信度 = 全 segments 的 min(avg_logprob)，
        无段 → None。真实语音通常 > -0.5，噪声幻觉普遍 < -1.0（实测台账 §八 病 4）。
        prompt：受控上下文偏置（initial_prompt），专名/热词压错识别；不回灌解码状态。"""
        if self._state != "ready" or self._model is None:
            raise RuntimeError("faster-whisper 未 ready")
        audio = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
        t = time.time()
        with self._lock:
            segments, _ = self._model.transcribe(
                audio,
                language=self.cfg.get("language", "zh"),
                beam_size=int(self.cfg.get("beam_size", 5)),
                vad_filter=bool(self.cfg.get("vad_filter", True)),
                # 钉死 False（不留配置口）：上一轮文本回灌会让幻觉自我强化（实测小说式幻觉毒源）；
                # 上下文一致性由 initial_prompt 受控偏置补偿，不走解码回灌。
                condition_on_previous_text=False,
                no_speech_threshold=float(self.cfg.get("no_speech_threshold", 0.6)),
                initial_prompt=prompt or None,
            )
            segs = list(segments)
        text = "".join(s.text for s in segs).strip()
        conf = min((s.avg_logprob for s in segs), default=None)
        _log(f"[asr] {audio.size / SAMPLE_RATE:.1f}s -> {text!r} conf={conf} "
             f"({time.time() - t:.2f}s)")
        return text, conf

    def transcribe_sync(self, pcm: bytes, prompt: str | None = None) -> str:
        return self.transcribe_detail_sync(pcm, prompt=prompt)[0]


def create(cfg: dict) -> FasterWhisperProvider:
    return FasterWhisperProvider(cfg)
