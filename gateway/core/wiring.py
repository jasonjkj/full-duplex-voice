"""装配期懒加载（spec §七 拍板条 2）：启动期用 importlib 按 config.yaml 装配
vad/asr/llm/tts/audio 各域 facade + provider，组成 services 注入 session；
provider 指针解析不到 → 启动报错退出（fail-closed）。热路径不再动态 import。

services 契约（session/bff.py 顶部 docstring）：
  vad_create() / asr / llm / tts / tts_stream / tts_lookahead / audio /
  sentence_cfg / barge_in_rms / frame_ms / protocol_version / idle_close_minutes / idle_remind_s
"""
from __future__ import annotations

import asyncio
import copy
import functools
import importlib
from types import SimpleNamespace

from audio.core import codec
from vad.core.params import resolve_params


def _speaker_table(tts_cfg: dict, name: str | None) -> dict[str, str]:
    """某个 tts provider 的可选音色表（它自己的 `speakers:`，不跨 provider 借）。

    空表 = 这个引擎**没配可选项**，不代表引擎不支持换音色（例：edge 实现声明了
    SPEAKER 且吃 `speaker`，只是 config 没给 `speakers:` 时菜单就不下发该参数）；
    客户端据此把音色参数整块隐藏，服务端也把越界值丢掉（不会把火山的 voice_type 塞给 edge）。
    """
    entry = (tts_cfg.get("providers") or {}).get(name) or {}
    table = entry.get("speakers")
    if isinstance(table, dict) and table:
        return {str(k): str(v) for k, v in table.items()}
    return {}


def _enabled_names(table: dict) -> list[str]:
    """可下发给客户端的 provider：跳过 `fake`（e2e 专用）与 `enabled: false`。"""
    return [name for name, entry in table.items()
            if name != "fake" and (entry or {}).get("enabled", True) is not False]


#: provider 档位词（服务端事实）：客户端只拼接进下拉项文案，不硬编码、不翻译。
#:
#: 三个词的取舍（2026-11-06 拍板）：
#: 1. `local` 指**你自己部署的那台服务**，不是手机本机。写「本地」会被读成
#:    「装在这台手机上」，「自建」才准确。
#: 2. `paid` 指火山 Agent Plan 的**套餐额度**，不是按次扣款。「套餐」比「付费」
#:    更接近事实。
#: 3. 「本地 / 自建」这种斜杠并列在窄下拉里会占宽、还会被截断（360dp 屏可用
#:    宽度约 212dp），必须单选一个词。
TIER_LABELS = {
    "local": "自建",
    "free": "免费",
    "paid": "套餐",
}


def _provider_meta(entry: dict | None) -> dict:
    """某 provider 的显示名 / 说明 / 分类（全部来自它自己的配置声明）。

    - `label`：列表里给用户看的名字（没声明 = 客户端显示原始键）；
    - `desc`：这家在**这个槽**上怎么干活（没声明 = 不显示描述行，不编）；
    - `tier` / `tier_label`：local / free / paid（没声明 = 下拉项不拼档位词）。
    客户端只渲染，不按 provider 名写分支、不存文案表。
    """
    entry = entry or {}
    out = {"label": str(entry.get("label") or ""), "desc": str(entry.get("desc") or "")}
    tier = str(entry.get("tier") or "")
    if tier:
        out["tier"] = tier
        out["tier_label"] = TIER_LABELS.get(tier, tier)
    return out


def _param(key: str, label: str, options: list[str], default: str | None = None,
           labels: dict[str, str] | None = None) -> dict:
    """通用参数声明：客户端只按 `kind` 渲染，不认识任何 provider 名字。

    `labels` = 选项显示名（服务端下发）；没给 = 客户端显示原始值。
    """
    opts = [str(o) for o in options]
    d = str(default or "")
    if d not in opts:
        d = opts[0] if opts else ""
    out = {"key": key, "label": label, "kind": "enum",
           "options": opts, "default": d}
    if labels:
        out["labels"] = {str(k): str(v) for k, v in labels.items() if k in opts}
    return out


def _slot(default: str, options: list[str],
          params: dict[str, list[dict]] | None = None,
          meta: dict[str, dict] | None = None) -> dict:
    """一个槽的菜单：可选 provider + 默认项 + 参数表 + 各 provider 的能力说明。

    `meta.<provider>` = `{label, desc, tier?, tier_label?}`：显示名/描述/分类都是
    服务端事实，客户端只渲染（按 tier 分组、显示当前选中项的描述）。

    options 把**当前默认项提到第一位**：面板「默认 = options[0]」，不留「跟随默认」
    这种中间态（config 里选中的 provider 就是列表第一项）。
    """
    opts = [str(o) for o in options]
    d = str(default or "")
    if d in opts:
        opts = [d] + [o for o in opts if o != d]
    return {"default": d, "options": opts,
            "params": params or {}, "meta": meta or {}}


def build_override_menu(llm_cfg: dict, asr_cfg: dict, tts_cfg: dict) -> dict:
    """客户端能在 hello 里覆盖的**菜单**（真源在服务端，手机只负责渲染）。

    三个槽：`llm`（大脑）/ `asr`（听）/ `tts`（读）；`barge` 是「听」面板里的
    打断方式，值集合与显示名都由服务端下发。

    参数区一次做对契约：`menu.<slot>.params.<provider>` 是通用 schema
    （`key / label / kind / options / default / labels?`）。本轮声明 tts 的音色、
    llm 的上下文轮数（**只在 provider 自己声明了 `history_turns` 时才出现**）。
    客户端只按 kind 渲染，**不允许按 provider 名字写分支**。

    `menu.<slot>.meta.<provider>` 下发显示名（`label`）、能力说明（`desc`）
    与分类（`tier`/`tier_label`）。语气（mood）是内部能力、跟随 agent/上下文，
    **不向用户暴露**，因此不进 params。
    """
    from session.core.overrides import BARGE_MODES

    def slot_of(slot_cfg: dict, params: dict[str, list[dict]] | None = None) -> dict:
        provs = slot_cfg.get("providers") or {}
        opts = _enabled_names(provs)
        meta = {name: _provider_meta(provs.get(name)) for name in opts}
        return _slot(str(slot_cfg.get("provider") or ""), opts, params, meta)

    llm_provs = llm_cfg.get("providers") or {}
    choices = [str(c) for c in (llm_cfg.get("history_choices") or [])]
    llm_params: dict[str, list[dict]] = {}
    for name in _enabled_names(llm_provs):
        entry = llm_provs.get(name) or {}
        turns = entry.get("history_turns")
        llm_params[name] = []
        if choices and turns is not None:
            llm_params[name].append(_param("history_turns", "记住最近多少条消息",
                                           choices, default=str(turns)))

    tts_provs = tts_cfg.get("providers") or {}
    tts_params: dict[str, list[dict]] = {}
    for name in _enabled_names(tts_provs):
        specs: list[dict] = []
        spk = _speaker_table(tts_cfg, name)
        if spk:
            labels = (tts_provs.get(name) or {}).get("speaker_labels") or {}
            specs.append(_param("speaker", "音色", list(spk.keys()), labels=labels))
        tts_params[name] = specs

    return {
        "llm": slot_of(llm_cfg, llm_params),
        "asr": slot_of(asr_cfg),
        "tts": slot_of(tts_cfg, tts_params),
        "barge": list(BARGE_MODES),
        "barge_labels": {"auto": "自动（说话就停）", "keyword": "只认关键字", "off": "关"},
    }


def build_services(cfg: dict) -> SimpleNamespace:
    vad_bff = importlib.import_module("vad.bff")
    asr_bff = importlib.import_module("asr.bff")
    llm_bff = importlib.import_module("llm.bff")
    tts_bff = importlib.import_module("tts.bff")
    audio_bff = importlib.import_module("audio.bff")

    vad_cfg = cfg.get("vad") or {}
    llm_cfg = cfg.get("llm") or {}
    asr_cfg = cfg.get("asr") or {}
    tts_cfg = cfg.get("tts") or {}
    audio_cfg = cfg.get("audio") or {}
    audio_in = audio_cfg.get("in") or {}
    audio_out = audio_cfg.get("out") or {}
    gw_cfg = cfg.get("gateway") or {}

    # vad 是每会话工厂（VAD 持连接态）；启动期先试装一次，指针坏即 fail-closed
    vad_create = functools.partial(vad_bff.create, vad_cfg)
    vad_create()

    asr = asr_bff.create(asr_cfg)
    llm = llm_bff.create(llm_cfg)

    def llm_for(name=None):
        """按档名建 LLM 引擎（None = config 默认档）。

        只给 `Session.llm_engine` 用：客户端在 hello 里选了别的档位时按需建，
        建好的按档名缓存，第二个同档连接复用 —— 不是每连接一份引擎。
        """
        return llm_bff.create(llm_cfg if name is None else dict(llm_cfg, provider=name))

    from common.env import service_home
    tts_cache = service_home(cfg) / "cache" / "tts"
    tts = tts_bff.create(tts_cfg, cache_dir=tts_cache)
    # 每个 tts provider 自己的音色表（键 → voice_type）；按会话实际引擎取，不跨 provider 借
    speaker_maps = {name: _speaker_table(tts_cfg, name)
                    for name in _enabled_names(tts_cfg.get("providers") or {})}

    asr_engines: dict[str, object] = {}   # provider → 引擎（按需建、跨连接复用）
    tts_engines: dict[str, object] = {}   # provider → 引擎（按需建、跨连接复用）

    def asr_for(name=None):
        """按「听」槽选中的 provider 建 asr 引擎（None / 默认项 = 共享实例）。

        懒加载：首次用到才建（本地 whisper 模型不在启动期加载），建好的按名缓存，
        第二个同 provider 的连接复用。装配失败原样抛出，由 Session 回落默认。
        """
        if not name or name == asr_cfg.get("provider"):
            return asr
        eng = asr_engines.get(name)
        if eng is None:
            eng = asr_bff.create(dict(asr_cfg, provider=name))
            asr_engines[name] = eng
        return eng

    def _restrict(cfg: dict, chain) -> dict:
        """把**不在链里**的 provider 标 enabled: false（深拷贝，绝不动原 cfg）。

        引擎的兜底链是「active + 所有 enabled 的其他 provider」；不禁用就会在失败时
        借别的引擎出声（可能烧掉付费额度）。这里用于「说」的单引擎收口。
        """
        providers = copy.deepcopy(cfg.get("providers") or {})
        keep = set(chain)
        for name, entry in providers.items():
            if name == "fake" or name in keep:
                continue
            providers[name] = dict(entry or {}, enabled=False)
        return dict(cfg, providers=providers)

    def tts_for(name=None):
        """按「说」槽选中的 provider 建 tts 引擎（None / 默认项 = 共享实例）。

        **单引擎**：`tts_chain` 只有选中这一环，失败不会落回别的引擎补声
        （用户选免费档却在失败时被火山补声、烧付费额度是不可接受的代价）。
        """
        if not name or name == tts_cfg.get("provider"):
            return tts
        eng = tts_engines.get(name)
        if eng is None:
            cfg = _restrict(dict(tts_cfg, provider=name), [name])
            eng = tts_bff.create(cfg, cache_dir=tts_cache)
            tts_engines[name] = eng
        return eng

    # 客户端本地打断阈值：energy 模式才用（keyword 模式客户端不得凭音量掐播，
    # 否则咳嗽/响动会误打断——2026-10-31 实测拍板）。
    # 与 EnergyVAD 同源：走 resolve_params 单源解析，别再写一份 thr_idle/0.007 兜底。
    vad_entry = (vad_cfg.get("providers") or {}).get(vad_cfg.get("provider")) or {}
    barge_in_rms = float(resolve_params(None, vad_entry).values["thr_barge_guard"])
    barge_cfg = cfg.get("barge") or {}

    # 服务器侧 mp3→pcm 直通（免费档卡顿根治，2026-11-02）：
    # 缺省开启 —— A 档（edge/voice-alt）只能产 mp3，转成 pcm 让客户端走采样级
    # 无缝拼接，消除逐句独立解码的 encoder delay/padding 卡顿。改回 false = 老行为。
    transcode_pcm = bool(audio_out.get("transcode_mp3_to_pcm", True))

    async def _transcode(mime: str | None, data: bytes) -> tuple[str, bytes]:
        """mp3 → pcm：成功返回 (pcm_mime, pcm)；失败/非mp3/被关 → 原样返回。
        解码放线程（mp3 解码有 CPU 开销，不阻塞事件循环）。"""
        if not transcode_pcm or not mime or not (mime == "audio/mpeg"
                                                 or mime.startswith("audio/mpeg")):
            return mime or codec.MIME_MP3, data
        res = await asyncio.to_thread(audio_bff.decode_mp3_to_pcm, data)
        if res is None:
            return mime, data
        pcm, rate = res
        return audio_bff.pcm_mime(rate), pcm

    return SimpleNamespace(
        vad_create=vad_create,
        asr=asr,
        llm=llm,
        llm_create=llm_for,
        llm_engines={},          # 档名 → 引擎（按需建、跨连接复用）
        override_menu=build_override_menu(llm_cfg, asr_cfg, tts_cfg),
        tts=tts,
        speaker_maps=speaker_maps,  # tts provider → {菜单键: voice_type}
        asr_for=asr_for,         # 「听」槽 → asr 引擎（按需建、跨连接复用）
        asr_engines=asr_engines,  # 已建 asr 引擎（cleanup 时统一关闭）
        tts_for=tts_for,         # 「说」槽 → tts 引擎（单引擎、不跨引擎兜底）
        tts_engines=tts_engines,  # 已建 tts 引擎（cleanup 时统一关闭）
        tts_stream=tts_bff.stream_synth,
        tts_lookahead=int(tts_cfg.get("lookahead", 1)),
        audio=audio_bff,
        pcm_transcode=_transcode,  # (mime, data) → (mime, data)，mp3→pcm 直通（免费档根治）
        transcode_pcm=transcode_pcm,  # 开关（audio.out.transcode_mp3_to_pcm）
        sentence_cfg=tts_cfg.get("sentence"),
        barge_in_rms=barge_in_rms,
        barge_mode=str(barge_cfg.get("mode") or "auto"),
        barge_keywords=list(barge_cfg.get("keywords") or ["打断"]),
        barge_min_audio_s=float(barge_cfg.get("min_audio_s") or 0.3),
        barge_min_voice_ms=int(barge_cfg.get("min_voice_ms") or 500),
        barge_min_text_chars=int(barge_cfg.get("min_text_chars") or 2),
        barge_false_interruption_ms=int(
            barge_cfg.get("false_interruption_ms") or 1500),
        # 0 是合法值（关闭续播），所以不能用 `or` 兜默认。
        barge_resume_after_cut_ms=int(
            barge_cfg.get("resume_after_cut_ms", 2000)),
        barge_resume_retain_ms=int(
            barge_cfg.get("resume_retain_ms", 8000)),
        playback_cap_s=float((cfg.get("session") or {}).get("playback_cap_s") or 3),
        idle_close_minutes=float((cfg.get("session") or {}).get("idle_close_minutes") or 0),
        idle_remind_s=[float(m) * 60 for m in
                       ((cfg.get("session") or {}).get("idle_remind_minutes_before") or [])],
        frame_ms=int(audio_in.get("frame_ms", 20)),
        protocol_version=int(gw_cfg.get("protocol_version", 1)),
    )
