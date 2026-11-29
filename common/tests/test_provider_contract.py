"""provider 契约测试：asr / tts / vad 三个域的 `providers/` 目录逐个过一遍。

目的：把「插文件即注册」的隐含约定固化成断言 —— 新 provider 只要签名/能力位写歪，
测试先红，而不是运行到一半才发现。

纪律：
- **只读契约，不改 provider 签名**；
- 缺可选依赖的 provider 用 `pytest.skip` 跳过并打印原因（不因一个没装的包让整套红）。
"""
from __future__ import annotations

import ast
import importlib
import inspect
import textwrap
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]

#: 本仓自己的顶层包：这几个 import 失败是真 bug，不许当「缺依赖」跳过
FIRST_PARTY = {"asr", "tts", "vad", "audio", "common", "session", "gateway", "llm"}

#: asr 流式入口五件套（引擎按这组名字调用）
ASR_STREAM_ENTRIES = (
    "open_stream", "feed_stream", "drain_stream", "finish_stream", "abort_stream",
)


def _provider_stems(domain: str) -> list[str]:
    pdir = ROOT / domain / "providers"
    return sorted(
        f.stem for f in pdir.glob("*.py")
        if not f.stem.startswith("_") and f.stem != "__init__"
    )


def _load(domain: str, stem: str):
    """import provider 模块；缺第三方依赖 → skip（并带上原因）。"""
    try:
        return importlib.import_module(f"{domain}.providers.{stem}")
    except ModuleNotFoundError as e:
        missing = (e.name or "").split(".")[0]
        if missing in FIRST_PARTY:
            raise
        pytest.skip(f"{domain}.providers.{stem} 缺可选依赖 {missing!r}，跳过")


def _classes(mod) -> list[type]:
    """模块里定义的 provider 类（忽略 _ 开头的内部类）。"""
    return [o for name, o in inspect.getmembers(mod, inspect.isclass)
            if o.__module__ == mod.__name__ and not name.startswith("_")]


def _accepts(fn, kw: str) -> bool:
    return kw in inspect.signature(fn).parameters


def _require_entry(mod, name: str, domain: str, stem: str) -> None:
    assert callable(getattr(mod, name, None)), \
        f"{domain}/providers/{stem}.py 缺入口 {name}（引擎靠它装配）"


#: 各域的「provider 一定有」入口：用它把 provider 类和辅助类（如帧解析器）区分开
ENTRY_METHODS = {
    "asr": ("transcribe_sync", "transcribe_detail_sync"),
    "tts": ("synthesize_sync", "synthesize", "stream_sentence"),
}

#: TTS 的整句入口（二选一即可）与可选流式入口（声明 STREAMING 才许有）
TTS_WHOLE_ENTRIES = ("synthesize", "synthesize_sync")
TTS_ENTRIES = TTS_WHOLE_ENTRIES + ("stream_sentence",)

#: 能力位 → 它必须真读的形参名
TTS_CAPABILITY_PARAMS = (("EMOTION", "emotion"), ("SPEAKER", "speaker"),
                         ("SECTION", "section"))


def _provider_class(mod, domain: str, stem: str) -> type:
    """挑出 provider 类本身（避免把 Stream/JsonObjectScanner 这类辅助类当成 provider）。"""
    cands = [c for c in _classes(mod)
             if any(hasattr(c, m) for m in ENTRY_METHODS[domain])]
    assert cands, f"{domain}/providers/{stem}.py 找不到带 {ENTRY_METHODS[domain]} 的 provider 类"
    named = [c for c in cands if c.__name__.endswith("Provider")]
    return named[0] if len(named) == 1 else cands[0]


def _tts_entries_with_param(cls, param: str) -> list[str]:
    """provider 上真正接受某能力形参的入口方法名。"""
    return [name for name in TTS_ENTRIES
            if callable(getattr(cls, name, None))
            and _accepts(getattr(cls, name), param)]


def _param_is_read(cls, method: str, param: str) -> bool | None:
    """函数体是否真的读取了该形参。

    True  = 方法体里出现过以 Load 方式引用的同名变量（真读）
    False = 只在签名 / docstring 里出现（撒谎）
    None  = 拿不到源码（C 扩展 / 动态生成），静态无法判定 → 不误判
    """
    fn = getattr(cls, method, None)
    if fn is None or not _accepts(fn, param):
        return None
    try:
        tree = ast.parse(textwrap.dedent(inspect.getsource(fn)))
    except (OSError, TypeError, SyntaxError):
        return None
    for node in ast.walk(tree):
        if (isinstance(node, ast.Name) and node.id == param
                and isinstance(node.ctx, ast.Load)):
            return True
    return False


def _declared(cls, attr: str) -> bool | None:
    """能力声明三态：True=声明 / False=明确不声明 / None=动态（静态不可判定）。

    与 common/emotion_policy.py、common/stream_policy.py 的三态语义一致：
    `False` 是确定的「不会」，`None` 是「看配置」。
    """
    raw = getattr(cls, attr, "__absent__")
    if raw == "__absent__":
        return False
    if raw is None:
        return None
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, str):
        return raw.strip().lower() not in ("", "none")
    if isinstance(raw, dict):
        return str(raw.get("mode", "none")).strip().lower() not in ("", "none")
    return None


# ---------------------------------------------------------------- asr
@pytest.mark.parametrize("stem", _provider_stems("asr"))
def test_asr_provider_contract(stem):
    mod = _load("asr", stem)
    _require_entry(mod, "create", "asr", stem)
    cls = _provider_class(mod, "asr", stem)

    assert callable(getattr(cls, "transcribe_sync", None)), \
        f"asr.providers.{stem} 缺 transcribe_sync（引擎唯一必需入口）"
    detail = getattr(cls, "transcribe_detail_sync", None)
    assert detail is None or callable(detail)

    streaming = getattr(cls, "STREAMING", False)
    if streaming is True:                       # 声明能力 ⇒ 流式入口必须齐
        for name in ASR_STREAM_ENTRIES:
            assert callable(getattr(cls, name, None)), \
                f"asr.providers.{stem} 声明 STREAMING 但缺 {name}"
    elif streaming is False:                    # 不声明 ⇒ 不许留半套流式入口
        assert not hasattr(cls, "open_stream"), \
            f"asr.providers.{stem} 未声明 STREAMING 却带 open_stream"
    # streaming is None = 「我的能力看配置/方法」，两个方向都不硬判


# ---------------------------------------------------------------- tts
@pytest.mark.parametrize("stem", _provider_stems("tts"))
def test_tts_provider_contract(stem):
    mod = _load("tts", stem)
    _require_entry(mod, "create", "tts", stem)
    cls = _provider_class(mod, "tts", stem)

    # 引擎两种形态都认：同步 synthesize_sync，或异步 synthesize
    has_sync = callable(getattr(cls, "synthesize_sync", None))
    has_async = callable(getattr(cls, "synthesize", None))
    assert has_sync or has_async, \
        f"tts/providers/{stem}.py 既没有 synthesize_sync 也没有 synthesize"

    streaming = getattr(cls, "STREAMING", False)
    if streaming is True:
        assert callable(getattr(cls, "stream_sentence", None)), \
            f"tts/providers/{stem}.py 声明 STREAMING 但缺 stream_sentence"
    elif streaming is False:
        assert not hasattr(cls, "stream_sentence"), \
            f"tts/providers/{stem}.py 未声明 STREAMING 却带 stream_sentence"

    # 能力位 ⇒ 参数真实存在（否则引擎按能力传参会 TypeError，被当成链环失败）
    emotion = getattr(cls, "EMOTION", False)
    if emotion:
        fns = [f for f in (getattr(cls, n, None) for n in
                           ("synthesize_sync", "synthesize", "stream_sentence")) if f]
        assert any(_accepts(f, "emotion") for f in fns), \
            f"tts/providers/{stem}.py 声明 EMOTION 但入口没有 emotion 参数"

    speaker = getattr(cls, "SPEAKER", False)
    if speaker:
        fns = [f for f in (getattr(cls, n, None) for n in
                           ("synthesize_sync", "synthesize", "stream_sentence")) if f]
        assert any(_accepts(f, "speaker") for f in fns), \
            f"tts/providers/{stem}.py 声明 SPEAKER 但入口没有 speaker 参数"

    mime = getattr(cls, "MIME", None)
    if mime is not None:
        assert isinstance(mime, str) and mime, \
            f"tts/providers/{stem}.py 的 MIME 必须是非空字符串（引擎按它标格式）"


@pytest.mark.parametrize("stem", _provider_stems("tts"))
def test_tts_entry_signature_is_uniform(stem):
    """统一签名（2026-11-05 契约）：

    - 整句入口二选一：`synthesize(text, ...)` / `synthesize_sync(text, ...)`；
    - 第一个业务形参必须叫 `text`；
    - 能力形参（emotion / speaker / section）**必须可选**（有默认值），否则引擎在没能力时会 TypeError；
    - 流式入口 `stream_sentence(text, ...)` 同规矩。
    """
    mod = _load("tts", stem)
    cls = _provider_class(mod, "tts", stem)

    entries = [n for n in TTS_WHOLE_ENTRIES if callable(getattr(cls, n, None))]
    assert entries, \
        f"tts/providers/{stem}.py: 缺整句入口 {TTS_WHOLE_ENTRIES}（保底路径不能断）"

    for name in (n for n in TTS_ENTRIES if callable(getattr(cls, n, None))):
        params = list(inspect.signature(getattr(cls, name)).parameters.values())
        assert params and params[0].name == "self", \
            f"tts/providers/{stem}.py: {cls.__name__}.{name} 必须是实例方法（第一个形参 self）"
        business = params[1:]
        assert business and business[0].name == "text", \
            f"tts/providers/{stem}.py: {cls.__name__}.{name} 的第一个业务形参必须叫 text（引擎按位置传）"
        for p in business:
            if p.name in ("emotion", "speaker", "section"):
                assert p.default is not inspect.Parameter.empty, \
                    (f"tts/providers/{stem}.py: {cls.__name__}.{name} 的能力形参 "
                     f"{p.name!r} 必须可选（缺省 None）；必填能力形参会让没这项能力的调用直接 TypeError")


@pytest.mark.parametrize("stem", _provider_stems("tts"))
def test_tts_capability_declarations_are_honest(stem):
    """能力声明必须诚实（2026-11-05 契约）：

    - 声明 `EMOTION` ⇒ 入口真有 `emotion` 形参，且**函数体真的读取它**（docstring 里提不算）；
    - 声明 `SPEAKER` ⇒ 入口真有 `speaker` 形参，且函数体真的读取它；
    - 声明 `SECTION` ⇒ 入口真有 `section` 形参，且函数体真的读取它（段落 id，火山 `section_id`）；
    - **明确不声明**（缺失 / `False` / `"none"`）⇒ 连形参都不许有。

    `EMOTION = None` / `SPEAKER = None` / `SECTION = None` = 「能力看配置」（如 fake 探针），
    静态无法判定，两个方向都不硬判 —— 这一条只能靠 review。
    """
    mod = _load("tts", stem)
    cls = _provider_class(mod, "tts", stem)

    for attr, param in TTS_CAPABILITY_PARAMS:
        declared = _declared(cls, attr)
        entries = _tts_entries_with_param(cls, param)
        if declared is None:
            continue                                    # 动态能力：静态判不了
        if declared:
            assert entries, (
                f"tts/providers/{stem}.py: {cls.__name__} 声明 {attr} 但没有任何入口"
                f"（{TTS_ENTRIES}）接受 {param} 形参（声明了却传不进去 = 不诚实）")
            for name in entries:
                assert _param_is_read(cls, name, param) is not False, (
                    f"tts/providers/{stem}.py: {cls.__name__}.{name} 声明 {attr}，"
                    f"但函数体没有真正读取 {param}（只在 docstring/签名里提 = 撒谎）")
        else:
            assert not entries, (
                f"tts/providers/{stem}.py: {cls.__name__} 未声明 {attr}，却仍有入口 "
                f"{entries} 带 {param} 形参（不声明能力的 provider 不该有这个形参）")


def test_edge_direct_default_voice_is_frozen():
    """判据 3（2026-11-05 冻结）：edge-direct 固定默认音色，本轮不改。"""
    from tts.providers.edge_direct import create as create_edge

    assert create_edge({}).voice == "zh-CN-XiaoxiaoNeural"


# ---------------------------------------------------------------- vad
@pytest.mark.parametrize("stem", _provider_stems("vad"))
def test_vad_provider_contract(stem):
    mod = _load("vad", stem)
    _require_entry(mod, "create", "vad", stem)

    vad = mod.create({})                        # 装配不应依赖模型/网络
    for name in ("push", "flush", "reset"):
        assert callable(getattr(vad, name, None)), \
            f"vad.providers.{stem} 产物缺 {name}（Vad Protocol 要求）"
    assert _accepts(vad.push, "barge_guard"), \
        f"vad.providers.{stem} 的 push 缺 barge_guard 参数"
