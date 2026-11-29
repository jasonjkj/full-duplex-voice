"""tts 引擎：provider 链装配（fail-closed）+ 串行合成 + 全链失败 → None 不抛。

链序：active（provider 指针）+ 注册表中其余已启用项按声明序兜底（fake 永不入链，
除非它本身就是 active —— e2e 场景）。

**流式路裁决**不由 provider 决定，也不由本引擎硬编码，而是交给策略层：
`common/stream_policy.py` 把「provider 有没有流式实现（能力）」和
「config 想不想用流式（stream: auto/on/off 策略）」拆成两件事，再裁决。
- `auto`（缺省）= 支持就流式（用户要的默认行为）
- `on` / `off` = 强制流式 / 强制整句（老配置的 `true`/`false` 等价于 on/off）
**语气路裁决**同理（第二个能力维度，与流式同构）：provider 声明 `EMOTION`
（会不会表达语气）× config `emotion.enabled: auto/on/off`（要不要）→ 
`common/emotion_policy.py` 裁决。关键差异：**语气按「正在用的这一环」逐环裁决**
（兜底落到哪环就按哪环的能力重裁一次），因为「文本里的情绪标签剥不剥」取决于
最终落到哪一环 —— 火山认内联标签，edge 会把方括号当字念出来。
"""
from __future__ import annotations

import asyncio
import importlib.util
import time
from pathlib import Path
from typing import AsyncIterator

from .clean import clean_for_tts
from .emotion import decide_mood

# 跨域共享策略（铁律 4：延迟加载，不在模块顶层 import 别的域——这里只 import 叶子模块）
from common.stream_policy import describe_capability, resolve_stream
from common.emotion_policy import describe_emotion_capability, resolve_emotion


from common.runlog import log as _log  # 统一落点：控制台 + .local/logs/voice.log


async def _timed(chunks: AsyncIterator[bytes], timeout: float | None):
    """给流式迭代套整体超时：慢 = 失败，落回整句（照搬整句链的超时纪律）。

    无论正常收敛、超时、抛错还是被取消，都保证关闭底层异步生成器，
    否则 provider 的 `async with ws_connect(...)` 不会确定性退出 → WebSocket 泄漏。
    """
    it = chunks.__aiter__()
    aclose = getattr(it, "aclose", None)
    try:
        if not timeout:
            async for c in it:
                yield c
            return
        deadline = time.time() + timeout
        while True:
            left = deadline - time.time()
            if left <= 0:
                raise TimeoutError(f"tts 流式整体超时（{timeout}s）")
            try:
                chunk = await asyncio.wait_for(it.__anext__(), left)
            except StopAsyncIteration:
                return
            yield chunk
    finally:
        if aclose is not None:
            try:
                await aclose()
            except Exception:
                pass

#: 缺省产出格式：provider 未声明 MIME 时的兜底，等价于历史行为（一律按 mp3）。
#: 与 audio/core/codec.py 的 DEFAULT_MIME 同源，此处刻意不 import audio 域——
#: 铁律 4：跨域只在装配期/函数内延迟加载，且「谁产出音频」不该反过来依赖「谁播放音频」。
FALLBACK_MIME = "audio/mpeg"


def _mime_of(prov) -> str:
    """读 provider 的产出格式声明；老 provider 没声明 → 缺省 mp3。"""
    return getattr(prov, "MIME", None) or FALLBACK_MIME


def _speaker_kw(prov, speaker: str | None) -> dict:
    """音色覆盖只投给**声明了 SPEAKER 能力**的环。

    兜底落到 edge / voice-alt 时静默忽略 —— 它们没有这个参数，硬塞会 TypeError，
    被当成链环失败反而丢音（框架承诺 4：无能力不崩）。
    能力声明兼容 `None = 看方法`（与 STREAMING / EMOTION 同款）。
    """
    if not speaker:
        return {}
    cap = getattr(prov, "SPEAKER", False)
    if cap is None:                       # 「我的能力看配置」→ 转问方法
        fn = getattr(prov, "speaker_capable", None)
        cap = bool(fn()) if callable(fn) else False
    return {"speaker": speaker} if cap else {}


def _section_kw(prov, section: str | None) -> dict:
    """跨句段落 id 只投给**声明了 SECTION 能力**的环（火山 `additions.section_id`）。

    用途：我们每句一次请求，同一轮的句子共用一个 id，服务端据此保持整段语气连贯。
    兜底环没有这个概念（edge / voice-alt / MiMo），硬塞会被当链环失败，静默忽略。
    """
    if not section:
        return {}
    cap = getattr(prov, "SECTION", False)
    if cap is None:                       # 「我的能力看配置」→ 转问方法
        fn = getattr(prov, "section_capable", None)
        cap = bool(fn()) if callable(fn) else False
    return {"section": section} if cap else {}


#: 老硬编码表：仅作**向后兼容兜底**（type 名与模块文件名不一致的历史遗留）。
#: 新 provider 不需要在这里登记——`_resolve_module()` 会按 `providers/` 目录自动发现
#: （type 名 → `providers/<type 下划线化>.py`），插文件即注册，引擎零改动。
TYPE_MODULES = {
    "edge_tts": "edge_direct",           # 历史命名：模块名 != type
}

#: health 用：这些 type 依赖外部 pip 包，装配后要能报「包装没装」
TYPE_IMPORTABLE = {"edge_tts": "edge_tts"}


def _discover_provider_modules() -> dict[str, str]:
    """扫描本域 `providers/` 目录，把 <模块名>.py 全部登记为可用 type。

    约定：**模块文件名即 type 名（连字符自动转下划线）**。
    新增 provider = 往 providers/ 丢一个文件，引擎/config 一行不改。
    """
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


def _resolve_module(ptype: str) -> str | None:
    """type → provider 模块名。先查老表（兼容历史命名），再查目录发现。"""
    if ptype in TYPE_MODULES:
        return TYPE_MODULES[ptype]
    discovered = _discover_provider_modules()
    return discovered.get(ptype) or discovered.get(ptype.replace("-", "_"))


class TtsEngine:
    def __init__(self, cfg: dict, *, cache_dir: Path | None = None):
        """cfg = 整个 tts 段（provider 指针 + providers 注册表 + concurrency/lookahead）。"""
        self.cfg = cfg
        name = cfg.get("provider")
        table = cfg.get("providers") or {}
        if name not in table:
            raise ValueError(f"tts.provider 指向 {name!r}，providers 中没有该项")
        if (table[name] or {}).get("enabled", True) is False:
            raise ValueError(f"tts provider {name!r} 未启用（enabled: false）")
        self.active_name = name
        chain_names = [name] + [n for n, e in table.items()
                                if n != name and n != "fake"
                                and (e or {}).get("enabled", True) is not False]
        # 每环带 timeout_s（可配，缺省 None=不超时）：慢 = 失败，超时自动落下一环。
        # 防 MiMo 高峰期单句 91s 堵死串行管线（实测台账 §八 病 1）。
        #
        # 备用环装配失败（典型：mimo_tts 的 ${MIMO_API_KEY} 没配）**只跳过该环并告警**，
        # 不拖死整机。2026-11-27：默认档是免费的 edge-direct，却被一个「不推荐、只是第三环
        # 兜底」的付费 provider 缺密钥卡住 → 换机器/公开仓默认配置直接起不来。
        # 现役环（chain[0]）仍 fail-closed：用户选的档装配不起来必须硬报错，不许静默替换。
        self.chain: list[tuple[str, object, float | None]] = []
        #: 跳过的备用环 → 原因（诊断用：`tts chain` / health 能查到「谁不在链上、为什么」）
        self.skipped_chain: dict[str, str] = {}
        for n in chain_names:
            try:
                prov = self._build(n, table[n])
            except Exception as exc:
                if n == name:
                    raise
                self.skipped_chain[n] = str(exc)
                _log(f"WARN tts: 备用环 {n} 装配失败，已跳过（现役 {name} 不受影响）：{exc}")
                continue
            self.chain.append((n, prov, (table[n] or {}).get("timeout_s")))
        self.concurrency = int(cfg.get("concurrency", 1))
        self.lookahead = int(cfg.get("lookahead", 1))
        self.cache_dir = cache_dir or Path.home() / ".doubao" / "voice" / "cache" / "tts"
        # 装配期就裁决一次（结果可读、可查、可测；热路径不再判断开关）
        self._resolution = self._resolve_stream()
        self._log_resolution_once()
        # 语气线：tts 顶层 `emotion:` 段（不写 = {} = 整条线不生效，等价改造前行为）
        self.emotion_cfg = cfg.get("emotion") or {}
        self._emotion_warned: set[str] = set()
        self._emotion_sample_mood = decide_mood("", self.emotion_cfg)
        self._log_emotion_once()

    def _build(self, name: str, entry: dict):
        entry = entry or {}
        ptype = entry.get("type") or name
        module = _resolve_module(ptype)
        if module is None:
            raise ValueError(
                f"tts provider {name!r} 类型 {ptype!r} 无实现"
                f"（providers/ 目录里没有 {ptype}.py，也没有在 TYPE_MODULES 登记）")
        import importlib
        mod = importlib.import_module(f".providers.{module}", __package__.rsplit(".", 1)[0])
        return mod.create(entry)

    # ------------------------------------------------------------ 流式路裁决
    def _resolve_stream(self):
        """active 环能力 × config 策略 → 裁决（只认 active，绝不借兜底环能力）。"""
        name, prov, _t = self.chain[0]
        entry = (self.cfg.get("providers") or {}).get(name) or {}
        return resolve_stream(entry, prov, label=f"tts:{name}")

    def _log_resolution_once(self) -> None:
        r = self._resolution
        if r.mismatch:
            _log(f"[tts] ⚠️ {r.reason}")
        elif r.use_stream:
            _log(f"[tts] {r.reason}")

    # ------------------------------------------------------------ 语气路裁决
    def _mood_of(self, text: str, override: str | None = None,
                 base_mood: str | None = None) -> str | None:
        """本句的中立 mood：`override` 直接顶掉整条链；`base_mood` 只顶掉 P4 兜底层。

        两者语义不同，别混：
         - `override`（老参数）= 这一句就是它了，P1/P2 全跳过；
         - `base_mood`（按连接覆盖）= 只换基调，**P1 情绪标签 / P2 语境规则仍优先** ——
           否则手机选了「温柔」，「哈哈哈」也被判温柔，规则表白配。
        """
        if override is not None:
            return override
        return decide_mood(text, self.emotion_cfg, base=base_mood)

    def _resolve_emotion(self, name: str, prov, mood: str | None):
        """**这一环**的语气裁决（每环独立，绝不拿 active 的裁决去喂兜底环）。"""
        entry = (self.cfg.get("providers") or {}).get(name) or {}
        return resolve_emotion(entry, prov, mood, lane=name,
                               emotion_cfg=self.emotion_cfg, label=f"tts:{name}")

    def _log_emotion_once(self) -> None:
        """装配期打一次：让人在启动日志里就能回答「会不会有语气 / 为什么没有」。"""
        if not self.emotion_cfg:
            return
        name, prov, _t = self.chain[0]
        r = self._resolve_emotion(name, prov, self._emotion_sample_mood)
        if r.mismatch or r.dropped:
            _log(f"[tts] ⚠️ {r.reason}")
        elif r.value is not None:
            _log(f"[tts] 语气线生效：{r.reason}")

    def _note_emotion_drop(self, name: str, r) -> None:
        """运行期丢弃只记一次（每环一条），避免每句刷屏。"""
        if not (r.dropped or r.mismatch) or name in self._emotion_warned:
            return
        self._emotion_warned.add(name)
        _log(f"[tts] 语气: {r.reason}")

    @property
    def stream_resolution(self):
        """装配期裁决结果（`use_stream` / `capability` / `policy` / `reason` / `mismatch`）。"""
        return self._resolution

    def can_stream(self) -> bool:
        """**要不要走流式**（裁决结果，不是能力）。

        只有 active 环自己具备流式能力、且策略允许才算 True。
        关键：绝不借用兜底环的能力 —— 否则 A 档（active=edge-direct）会偷偷走链上
        B 档环的流式，「用 A 档配置却在烧 B 档的额度、出 B 档的音」。
        现代码请读 `stream_resolution` 拿完整理由；本方法保留给老调用方。
        """
        return self._resolution.use_stream

    def _active_mime(self) -> str:
        """active 环声明的产出格式（本句没出音频时仍要给前端一个说法）。"""
        return _mime_of(self.chain[0][1])

    async def stream_sentence_ex(self, text: str,
                                 emotion: str | None = None,
                                 base_mood: str | None = None,
                                 base_speaker: str | None = None,
                                 base_section: str | None = None) -> AsyncIterator[tuple[bytes, str]]:
        """逐音频分片产出 `(chunk, mime)` —— **带产出格式**，pipeline/channel 用这个。

        契约保底：**裁决为「走整句」时，等价于整句产出一段**（下游不需要分支）。
        流式失败 → 落回整句链（从 active 开始照常兜底），绝不外抛。
        mime 取**实际产出那一环**的声明：兜底链各环格式可以不同
        （active 出 pcm、兜底环出 mp3），落到哪环就报哪环，前端才解得对。

        `base_speaker` = 按连接覆盖的音色（缺省 = 各环自己的 `speaker` 配置）；
        只有声明了 `SPEAKER` 能力的环会吃，兜底到 edge / voice-alt 时忽略。
        `base_section` = 本轮跨句段落 id（同一轮的句子共用），只有声明 `SECTION`
        能力的环会吃 —— 服务端据此保持整段语气连贯。

        **清洗时机**：只在**真正投喂某一环之前**按该环规则清洗；流式失败落回
        `synthesize_ex` 时交还**原始文本**，由每一环各自重洗。绝不把 active 环洗过的
        文本喂给兜底环 —— 否则降级方向会「只减不增」（active 剥掉的标签，备环再也拿不回来）。
        """
        mood = self._mood_of(text, emotion, base_mood)
        name, prov, timeout = self.chain[0]
        r = self._resolve_emotion(name, prov, mood)
        self._note_emotion_drop(name, r)
        if self._resolution.use_stream:
            body = clean_for_tts(text, strip_tags=r.strip_tags)
            n = 0
            kws = {} if r.value is None else {"emotion": r.value}
            kws.update(_speaker_kw(prov, base_speaker))
            kws.update(_section_kw(prov, base_section))
            if body:
                try:
                    async for chunk in _timed(prov.stream_sentence(body, **kws), timeout):
                        n += 1
                        yield chunk, _mime_of(prov)
                except Exception as e:
                    _log(f"[tts] 流式链环 {name} 失败: {type(e).__name__}: {e}")
                    # 已经吐过分片 = 用户已经听到这一句 → **绝不再兜整句**：
                    # 整句合成本来就是从第一个字开始，重发一遍等于「读到一半又从头念」，
                    # 而字幕按句号去重不会重复下发，表现为「文本没变、声音读两遍」。
                    # 半句截断由上层按 last=True 正常收尾（宁可少一句，不许重念）。
                    if n:
                        return
                else:
                    if n:
                        return
        # 落回整句链：传**原始文本**，每个环按自己的能力重裁 + 重洗（落哪环按哪环办）。
        data, mime = await self.synthesize_ex(text, emotion=mood, base_mood=base_mood,
                                              base_speaker=base_speaker,
                                              base_section=base_section)
        if data:
            yield data, mime

    async def stream_sentence(self, text: str,
                              emotion: str | None = None) -> AsyncIterator[bytes]:
        """老签名：只要分片，不要格式（bff CLI / 老调用方 / 单测）。"""
        async for chunk, _mime in self.stream_sentence_ex(text, emotion=emotion):
            yield chunk

    async def synthesize_ex(self, text: str,
                            emotion: str | None = None,
                            base_mood: str | None = None,
                            base_speaker: str | None = None,
                            base_section: str | None = None) -> tuple[bytes | None, str]:
        """全链兜底；返回 `(data, mime)`。全链失败 → (None, active 环格式)。

        理由同 stream_sentence_ex：落到兜底环时格式可能变，按 active 环的声明
        去解兜底环的音频会解出一串噪音，所以格式必须跟数据一起走。

        **清洗与语气裁决都在环内做**（2026-10-31 改）：
        情绪标签剥不剥取决于**这一句最终落到哪一环**（火山认内联标签、edge 会念方括号），
        所以不能在进链前统一洗一次 —— 逐环重裁、逐环清洗，落哪环按哪环办。
        音色覆盖（`base_speaker`）同样逐环裁决：只有声明 SPEAKER 的环吃。
        """
        mood = self._mood_of(text, emotion, base_mood)
        for name, prov, timeout in self.chain:
            r = self._resolve_emotion(name, prov, mood)
            self._note_emotion_drop(name, r)
            body = clean_for_tts(text, strip_tags=r.strip_tags)
            if not body:                      # 清洗后不可读 → 该句跳过，不浪费一次网络往返
                return None, self._active_mime()
            try:
                kws = {} if r.value is None else {"emotion": r.value}
                kws.update(_speaker_kw(prov, base_speaker))
                kws.update(_section_kw(prov, base_section))
                if hasattr(prov, "synthesize_sync"):
                    coro = asyncio.to_thread(prov.synthesize_sync, body, self.cache_dir, **kws)
                else:
                    coro = prov.synthesize(body, **kws)
                # 超时 → 放弃本环结果落下一环；底层线程取消不了，残骸结果丢弃
                data = await asyncio.wait_for(coro, timeout) if timeout else await coro
                if data:
                    if name != self.active_name:
                        # 落到兜底环 = 现役环失败/超时。兜底环可能是付费档（火山 / mimo），
                        # 打一行便于事后对账；不阻断、不改链序（档位仍是用户选的）。
                        _log(f"[tts] 兜底环 {name} 接手（现役 {self.active_name} 未成功），该环可能计费")
                    return data, _mime_of(prov)
            except TimeoutError:
                _log(f"[tts] 链环 {name} 超时({timeout}s)，落下一环")
            except Exception as e:
                _log(f"[tts] 链环 {name} 失败: {type(e).__name__}: {e}")
        return None, self._active_mime()

    async def synthesize(self, text: str, emotion: str | None = None) -> bytes | None:
        """老签名：只要音频，不要格式。全链失败 → None（session 跳过该句不中断轮）。"""
        data, _mime = await self.synthesize_ex(text, emotion=emotion)
        return data

    async def close(self) -> None:
        """关闭兜底链各环 provider 的 HTTP/WS 会话（幂等；进程退出时调用）。"""
        seen: set[int] = set()
        for _name, prov, _timeout in self.chain:
            if id(prov) in seen:
                continue
            seen.add(id(prov))
            close = getattr(prov, "close", None) or getattr(prov, "aclose", None)
            if close is not None:
                await close()

    def chain_status(self) -> dict:
        """health / CLI 用：链序、各环能力、以及本次裁决结果（**不含任何 key**）。

        比布尔更可读：每环都写明「会不会流式 + 靠什么声明的」，
        active 环还给出裁决理由（策略/能力/mismatch），排查不用猜。
        """
        rings = []
        for name, prov, _timeout in self.chain:
            ptype = getattr(prov, "type", name)
            mod = TYPE_IMPORTABLE.get(ptype)
            available = importlib.util.find_spec(mod) is not None if mod else True
            cap = describe_capability(prov)
            rings.append({
                "name": name,
                "type": ptype,
                "available": available,
                "streaming": cap["streaming"],          # 能力（会不会）
                "declared_by": cap["declared_by"],      # 怎么声明的
                "emotion": describe_emotion_capability(prov),   # 语气能力（会不会 + 怎么声明）
                "mime": _mime_of(prov),                 # 产出格式（落这环就发这环的）
                "active": name == self.active_name,
            })
        return {
            "active": self.active_name,
            "chain": rings,
            # 被跳过的备用环（缺密钥/类型无实现等）→ 原因；空 = 链完整。
            # 只写原因文本，装配报错里已脱敏（provider 构造只报「缺哪个变量」）。
            "skipped": dict(self.skipped_chain),
            "stream": self._resolution.as_dict(),       # 裁决（这次走不走 + 为什么）
            "emotion": self._emotion_status(),          # 语气线（会不会 + 这次有没有）
        }

    def _emotion_status(self) -> dict:
        """health 用：语气线的可读状态（**不含任何 key**）。

        回答三个问题：开了吗 / 基调是什么 / 现役这一环拿到基调后实际会怎样。
        `sample` 是拿 `base_mood` 在 active 环上真裁一次的结果 —— 排查「为什么没语气」不用猜。
        """
        cfg = self.emotion_cfg
        name, prov, _t = self.chain[0]
        sample = self._resolve_emotion(name, prov, self._emotion_sample_mood)
        return {
            "enabled": bool(cfg),
            "policy": str(cfg.get("enabled", "auto")).lower() if cfg else "off",
            "base_mood": cfg.get("base_mood") if cfg else None,
            "sources": cfg.get("sources") or {} if cfg else {},
            "maps_lanes": sorted(((cfg.get("maps") or {}) if cfg else {}).keys()),
            "sample": sample.as_dict(),
        }
