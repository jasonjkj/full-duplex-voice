"""按连接覆盖（hello.overrides）单测。

守的是四条红线：
 1. **缺省零变化**：不带 overrides / 服务端没菜单 → 行为与改造前逐字段一致。
 2. **白名单之外一律丢**：客户端永远拿不到「写任意配置」的口子，
    畸形数据只丢弃、不炸握手。
 3. **只影响自己这一路**：覆盖落在 Session 上，不动 services（别人不受影响）。
 4. **参数按选中 provider 声明校验**：音色/语气是「说」的下级，不跨引擎借。
"""
import pytest

from session.core.overrides import sanitize

MENU = {
    "llm": {"default": "gateway", "options": ["ark", "gateway"],
            "params": {"ark": [{"key": "history_turns", "kind": "enum",
                                "options": ["4", "10", "20"], "default": "20"}],
                       "gateway": []}},
    "asr": {"default": "volc", "options": ["volc", "sensevoice"], "params": {}},
    "tts": {
        "default": "volc-tts",
        "options": ["volc-tts", "edge"],
        "params": {
            "volc-tts": [
                {"key": "speaker", "kind": "enum", "options": ["kefu", "vv"],
                 "default": "kefu"},
                {"key": "mood", "kind": "enum", "options": ["tender", "fierce"],
                 "default": "tender"},
            ],
            "edge": [
                {"key": "mood", "kind": "enum", "options": ["tender"],
                 "default": "tender"},
            ],
        },
    },
    "barge": ["auto", "keyword", "off"],
}


def _named_tts(name):
    """只带回 active_name 的 tts 替身：验证 base_speaker 用**当前会话**引擎取映射。"""
    return type("Tts", (), {
        "active_name": name,
        "chain": [(name, None, None)],
        "chain_status": lambda self: {"active": self.active_name, "chain": []},
    })()


# --------------------------------------------------------------- sanitize
def test_empty_or_junk_input_yields_nothing():
    """非 dict / 空菜单 → 一律空（缺省零变化，老客户端不受影响）。"""
    assert sanitize(None, MENU) == ({}, [])
    assert sanitize("x", MENU) == ({}, [])
    assert sanitize({"llm": "ark"}, None) == ({}, [])
    assert sanitize({"llm": "ark"}, "nope") == ({}, [])


def test_unknown_key_is_dropped():
    """客户端传 yaml 路径也认不出来 —— 本模块只认三个槽 + 打断。"""
    clean, dropped = sanitize(
        {"llm.provider": "ark", "tts.providers.volc-plan-tts.api_key": "boom",
         "llm": "ark"}, MENU)
    assert clean == {"llm": "ark"}
    assert dropped == []          # 未知键静默丢（不记日志、不报错）


def test_out_of_menu_value_is_dropped():
    """值不在服务端菜单里 = 这项服务端没开，丢。"""
    clean, dropped = sanitize({"llm": "not-a-tier", "barge": "auto"}, MENU)
    assert clean == {"barge": "auto"}
    assert dropped == ["llm"]


def test_non_string_value_is_dropped():
    clean, dropped = sanitize({"llm": 42, "barge": None, "asr": ["volc"]}, MENU)
    assert clean == {}
    assert set(dropped) == {"llm", "barge", "asr"}


def test_empty_string_is_dropped():
    """空串是「没选」，不能当成有效值。"""
    assert sanitize({"llm": "  "}, MENU) == ({}, ["llm"])


def test_value_is_trimmed():
    assert sanitize({"llm": " ark "}, MENU)[0] == {"llm": "ark"}


def test_asr_and_tts_only_accepted_when_offered():
    """听/说与其余槽同一纪律：菜单里有才收，没有就丢。"""
    assert sanitize({"asr": "sensevoice", "tts": "edge"}, MENU) == (
        {"asr": "sensevoice", "tts": "edge"}, [])
    assert sanitize({"asr": "sensevoice", "tts": "edge"},
                    {"llm": ["ark"], "barge": []}) == ({}, ["asr", "tts"])


def test_legacy_voice_key_is_ignored():
    """`voice` 键已删除、不做兼容：老客户端传了就当未知键静默丢弃。"""
    assert sanitize({"voice": "free"}, MENU) == ({}, [])


# --------------------------------------------------------------- 参数
def test_params_validated_against_selected_tts():
    clean, dropped = sanitize(
        {"tts": "volc-tts", "params": {"tts": {"speaker": "vv", "mood": "fierce"}}},
        MENU)
    assert clean == {"tts": "volc-tts",
                     "params": {"tts": {"speaker": "vv", "mood": "fierce"}}}
    assert dropped == []


def test_params_without_slot_use_menu_default_provider():
    """没选「说」→ 参数按菜单默认 provider 校验（不猜、不跨引擎借）。"""
    clean, _ = sanitize({"params": {"tts": {"speaker": "vv", "mood": "tender"}}},
                        MENU)
    assert clean == {"params": {"tts": {"speaker": "vv", "mood": "tender"}}}


def test_params_outside_selected_provider_are_dropped():
    """edge 没声明 speaker → 选了 edge 再传 speaker 必须丢。"""
    clean, dropped = sanitize(
        {"tts": "edge", "params": {"tts": {"speaker": "vv", "mood": "fierce"}}},
        MENU)
    assert clean == {"tts": "edge"}
    assert set(dropped) == {"params.tts.speaker", "params.tts.mood"}


def test_params_for_undeclared_slot_are_dropped():
    """该 provider 没声明的参数 → 传了也丢（不写死分支，按 schema 走）。"""
    clean, dropped = sanitize(
        {"params": {"asr": {"language": "zh"}, "llm": {"turns": "20"}}}, MENU)
    assert clean == {}
    assert set(dropped) == {"params.asr", "params.llm"}


def test_unknown_param_key_is_dropped():
    clean, dropped = sanitize(
        {"tts": "volc-tts", "params": {"tts": {"speed": "1.5"}}}, MENU)
    assert clean == {"tts": "volc-tts"}
    assert dropped == ["params.tts.speed"]


def test_bool_param_kind_is_supported():
    """通用 schema 支持 bool（本轮未声明，但契约要能承接下一轮参数）。"""
    menu = {"llm": {"default": "a", "options": ["a"],
                    "params": {"a": [{"key": "memory", "kind": "bool",
                                      "default": "true"}]}}}
    assert sanitize({"params": {"llm": {"memory": "false"}}}, menu)[0] == {
        "params": {"llm": {"memory": "false"}}}
    assert sanitize({"params": {"llm": {"memory": "maybe"}}}, menu)[1] == [
        "params.llm.memory"]


# --------------------------------------------------------------- 握手
async def _hello(overrides=None, menu=MENU):
    from .test_session import make_session
    sess = make_session()
    await sess.services.asr.warmup()
    msg = {"type": "session.hello", "client": "android", "protocol": 1}
    if overrides is not None:
        msg["overrides"] = overrides
    sess.services.override_menu = menu
    await sess.on_hello(msg)
    return sess


@pytest.mark.asyncio
async def test_hello_without_overrides_echoes_empty_menu():
    """不带 overrides：生效值为空，ready 多带一个字段，其余字段老样。"""
    sess = await _hello()
    ev = sess.ws.events[-1]
    assert ev["type"] == "session.ready"
    assert ev["overrides"]["active"] == {}
    assert ev["overrides"]["menu"] == MENU
    assert ev["asr"]["provider"] == sess.asr.provider_name   # 听槽生效值随 ready 下发
    assert sess.barge_mode == "keyword"      # 服务端的默认，没被动过
    assert sess.base_mood is None


@pytest.mark.asyncio
async def test_hello_applies_barge_and_echoes_active():
    sess = await _hello({"barge": "auto"})
    assert sess.barge_mode == "auto"
    assert sess.ws.events[-1]["overrides"]["active"] == {"barge": "auto"}
    # 关键：只改自己，services 上的默认值没被动
    assert sess.services.barge_mode == "keyword"


@pytest.mark.asyncio
async def test_hello_barge_off_only_disables_auto_detection():
    """关 = 只关自动检测；本会话生效，共享默认不动（手动打断不走这条）。"""
    sess = await _hello({"barge": "off"})
    assert sess.barge_mode == "off"
    assert sess.services.barge_mode == "keyword"


@pytest.mark.asyncio
async def test_hello_rejects_value_outside_menu():
    sess = await _hello({"barge": "explode"})
    assert sess.barge_mode == "keyword"
    assert sess.ws.events[-1]["overrides"]["active"] == {}


@pytest.mark.asyncio
async def test_hello_without_menu_ignores_everything():
    """服务端没配菜单 → 覆盖整体不生效，握手照常完成。"""
    sess = await _hello({"barge": "auto"}, menu=None)
    assert sess.barge_mode == "keyword"
    assert sess.ws.events[-1]["type"] == "session.ready"


# --------------------------------------------------------------- 大脑
@pytest.mark.asyncio
async def test_llm_tier_switches_engine_only_for_this_session():
    """选档 → 本会话用新引擎，**共享的 services.llm 不动**（别人不受影响）。"""
    from .test_session import make_session
    sess = make_session()
    await sess.services.asr.warmup()
    built = []

    def fake_create(name=None):
        built.append(name)
        eng = type("Eng", (), {"provider_name": name, "model": f"m-{name}",
                               "history_turns": 20})()
        return eng

    sess.services.llm_create = fake_create
    sess.services.llm_engines = {}
    sess.services.override_menu = MENU
    await sess.on_hello({"type": "session.hello", "protocol": 1,
                         "overrides": {"llm": "gateway"}})
    assert sess.llm_engine.provider_name == "gateway"
    assert sess.services.llm is not sess.llm_engine       # 全局那个还在原地
    assert built == ["gateway"]


@pytest.mark.asyncio
async def test_llm_tier_engine_is_cached_across_sessions():
    """同档位第二个连接复用引擎（不是每连接一份）。"""
    from .test_session import make_session
    calls = []
    cache: dict = {}

    def fake_create(name=None):
        calls.append(name)
        return type("Eng", (), {"provider_name": name, "model": "m",
                                "history_turns": 20})()

    for _ in range(2):
        sess = make_session()
        await sess.services.asr.warmup()
        sess.services.llm_create = fake_create
        sess.services.llm_engines = cache       # 同一个缓存
        sess.services.override_menu = MENU
        await sess.on_hello({"type": "session.hello", "protocol": 1,
                             "overrides": {"llm": "ark"}})
        assert sess.llm_engine.provider_name == "ark"
    assert calls == ["ark"]          # 第二个连接没再建


@pytest.mark.asyncio
async def test_llm_tier_build_failure_keeps_choice_and_reports():
    """装配失败（缺 key / 地址错）→ **不换档**：留用户选择、报错让用户手动切。

    2026-11-14 主人拍板：用户选的档可能是有额度/付费的一档，服务端自动回落默认档
    = 替用户花钱；失败只报告 + 客户端弹窗，档位与 overrides 保持原样。
    """
    from .test_session import make_session
    sess = make_session()
    await sess.services.asr.warmup()

    def boom(name=None):
        raise RuntimeError("no such provider")

    sess.services.llm_create = boom
    sess.services.llm_engines = {}
    sess.services.override_menu = MENU
    await sess.on_hello({"type": "session.hello", "protocol": 1,
                         "overrides": {"llm": "gateway"}})
    assert sess.overrides["llm"] == "gateway"          # 用户选择原样保留
    assert sess.llm_engine is not sess.services.llm   # 绝不静默用默认档
    assert sess.llm_engine.provider_name == "gateway"
    assert sess.llm_engine is sess.llm_engine         # 失败桩稳定，不每次重建
    ready = next(e for e in sess.ws.events if e.get("type") == "session.ready")
    assert ready["llm"]["provider"] == "gateway"       # 回显的是用户选的档
    assert ready["overrides"]["active"]["llm"] == "gateway"
    errs = [e for e in sess.ws.events
            if e.get("type") == "error" and e.get("code") == "llm"]
    assert errs and "不会自动切换" in errs[-1]["text"]
    assert "gateway" in errs[-1]["text"]


@pytest.mark.asyncio
async def test_hello_history_turns_override_is_per_session():
    """上下文轮数是本会话窗口：共享引擎的 history_turns 不被改。"""
    sess = await _hello({"llm": "ark", "params": {"llm": {"history_turns": "4"}}})
    assert sess.history_turns == 4
    assert sess.services.llm.history_turns == 20


# --------------------------------------------------------------- 听 / 读
@pytest.mark.asyncio
async def test_slots_not_given_keep_default_engines():
    """不带听/说 → 本会话用 services 的默认引擎（缺省行为零变化）。"""
    sess = await _hello()
    assert sess.asr is sess.services.asr
    assert sess.tts is sess.services.tts


@pytest.mark.asyncio
async def test_asr_tts_switch_engines_only_for_this_session():
    """选听/说 → 本会话换引擎，**共享的 services 不动**（别人不受影响）。"""
    from asr.bff import create as asr_create
    from tts.bff import create as tts_create
    from .test_session import make_session

    sess = make_session()
    await sess.services.asr.warmup()
    slot_asr = asr_create({"provider": "fake", "providers": {"fake": {"text": "在呢"}}})
    slot_tts = tts_create({"provider": "fake", "providers": {"fake": {"type": "fake"}}})
    built = []

    def fake_asr(name):
        built.append(("asr", name))
        return slot_asr

    def fake_tts(name):
        built.append(("tts", name))
        return slot_tts

    sess.services.asr_for = fake_asr
    sess.services.tts_for = fake_tts
    sess.services.override_menu = MENU
    await sess.on_hello({"type": "session.hello", "protocol": 1,
                         "overrides": {"asr": "sensevoice", "tts": "edge"}})
    assert sess.asr is slot_asr and sess.tts is slot_tts
    assert sess.services.asr is not slot_asr       # 全局那对还在原地
    assert sess.services.tts is not slot_tts
    ready = next(e for e in sess.ws.events if e.get("type") == "session.ready")
    assert ready["overrides"]["active"] == {"asr": "sensevoice", "tts": "edge"}
    assert ready["asr"]["provider"] == slot_asr.provider_name
    assert built == [("asr", "sensevoice"), ("tts", "edge")]


@pytest.mark.asyncio
async def test_slot_build_failure_keeps_choice_and_reports():
    """引擎建不起来 → **不换档**：用失败桩顶住、保留 overrides，报错让用户手动切。"""
    from .test_session import make_session

    sess = make_session()
    await sess.services.asr.warmup()

    def boom(name):
        raise RuntimeError("no slot provider")

    sess.services.asr_for = boom
    sess.services.tts_for = boom
    sess.services.override_menu = MENU
    await sess.on_hello({"type": "session.hello", "protocol": 1,
                         "overrides": {"asr": "sensevoice", "tts": "edge",
                                       "params": {"tts": {"mood": "tender"}}}})
    # 档位与参数原样保留（不撤覆盖 = 不替用户做选择）
    assert sess.overrides == {"asr": "sensevoice", "tts": "edge",
                              "params": {"tts": {"mood": "tender"}}}
    assert sess.asr is not sess.services.asr       # 绝不静默用默认「听」档
    assert sess.tts is not sess.services.tts       # 绝不静默用默认「说」档
    assert sess.asr.state() == "failed"
    ready = next(e for e in sess.ws.events if e.get("type") == "session.ready")
    assert ready["overrides"]["active"] == sess.overrides
    assert ready["asr"]["provider"] == "sensevoice"
    assert ready["tts"]["active"] == "edge"
    errs = [e for e in sess.ws.events if e.get("type") == "error"]
    assert {e["code"] for e in errs} == {"asr", "tts"}
    assert all("不会自动切换" in e["text"] for e in errs)


@pytest.mark.asyncio
async def test_failed_asr_slot_refuses_transcribe_but_typing_still_works():
    """失败桩：语音一律 AsrNotReady（不偷用默认档），打字输入不依赖 ASR 照常放行。"""
    from asr.bff import AsrNotReady, TextSource
    from .test_session import make_session

    sess = make_session()
    await sess.services.asr.warmup()
    sess.services.asr_for = lambda name: (_ for _ in ()).throw(RuntimeError("boom"))
    sess.services.override_menu = MENU
    await sess.on_hello({"type": "session.hello", "protocol": 1,
                         "overrides": {"asr": "sensevoice"}})
    assert sess.asr.can_stream() is False          # 不开流，不冒充可用
    with pytest.raises(AsrNotReady):
        await sess.asr.transcribe(b"\x01\x00" * 1600)
    with pytest.raises(AsrNotReady):
        await sess.asr.transcribe_with_meta(b"\x01\x00" * 1600)
    assert sess.asr.filter_text("  你好  ", source=TextSource.TYPED) == "你好"


@pytest.mark.asyncio
async def test_failed_tts_slot_is_silent_not_swapped():
    """失败桩：合成返回空（本句静音），绝不落回默认「说」档。"""
    from .test_session import make_session

    sess = make_session()
    await sess.services.asr.warmup()
    sess.services.tts_for = lambda name: (_ for _ in ()).throw(RuntimeError("boom"))
    sess.services.override_menu = MENU
    await sess.on_hello({"type": "session.hello", "protocol": 1,
                         "overrides": {"tts": "edge"}})
    assert sess.tts.can_stream() is False
    assert await sess.tts.synthesize("你好") is None
    assert sess.tts.chain_status()["active"] == "edge"


@pytest.mark.asyncio
async def test_slots_reswitch_on_every_hello():
    """同一会话反复切槽：每次 hello 都重裁，不粘上一次结果；共享实例不被改。"""
    from asr.bff import create as asr_create
    from tts.bff import create as tts_create
    from .test_session import make_session

    def make_slot(text):
        a = asr_create({"provider": "fake", "providers": {"fake": {"text": text}}})
        t = tts_create({"provider": "fake", "providers": {"fake": {"type": "fake"}}})
        return a, t

    slots = {"a": make_slot("A"), "b": make_slot("B")}

    sess = make_session()
    await sess.services.asr.warmup()
    sess.services.asr_for = lambda name: slots[name][0]
    sess.services.tts_for = lambda name: slots[name][1]
    sess.services.override_menu = {
        "asr": {"default": "a", "options": ["a", "b"], "params": {}},
        "tts": {"default": "a", "options": ["a", "b"], "params": {}},
    }

    for want in ("a", "b", "a"):
        await sess.on_hello({"type": "session.hello", "protocol": 1,
                             "overrides": {"asr": want, "tts": want}})
        asr, tts = slots[want]
        assert sess.asr is asr and sess.tts is tts
        assert sess.services.asr is not asr
        assert sess.services.tts is not tts


# --------------------------------------------------------------- 音色 / 语气
@pytest.mark.asyncio
async def test_speaker_param_maps_to_voice_type_for_current_engine():
    """params.tts.speaker 是菜单键，映射用**本会话实际引擎**的表。"""
    from .test_session import make_session

    sess = make_session()
    await sess.services.asr.warmup()
    sess.services.tts_for = lambda name: _named_tts(name)
    sess.services.speaker_maps = {
        "volc-tts": {"kefu": "zh_female_kefunvsheng_uranus_bigtts",
                     "vv": "zh_female_vv_uranus_bigtts"},
    }
    sess.services.override_menu = MENU
    await sess.on_hello({"type": "session.hello", "protocol": 1,
                         "overrides": {"tts": "volc-tts",
                                       "params": {"tts": {"speaker": "vv"}}}})
    assert sess.base_speaker == "zh_female_vv_uranus_bigtts"


@pytest.mark.asyncio
async def test_speaker_is_not_borrowed_across_engines():
    """切到没声明 speaker 的引擎 → base_speaker 为空，不跨引擎借音色。"""
    from .test_session import make_session

    sess = make_session()
    await sess.services.asr.warmup()
    sess.services.tts_for = lambda name: _named_tts(name)
    sess.services.speaker_maps = {"volc-tts": {"vv": "zh_female_vv_uranus_bigtts"}}
    sess.services.override_menu = MENU
    await sess.on_hello({"type": "session.hello", "protocol": 1,
                         "overrides": {"tts": "edge",
                                       "params": {"tts": {"speaker": "vv"}}}})
    assert sess.base_speaker is None


@pytest.mark.asyncio
async def test_mood_param_becomes_base_mood():
    sess = await _hello({"params": {"tts": {"mood": "fierce"}}})
    assert sess.base_mood == "fierce"


@pytest.mark.asyncio
async def test_no_params_keeps_config_default():
    """不选音色/语气 → base_speaker / base_mood 都是 None（各环走自己的 config）。"""
    sess = await _hello()
    assert sess.base_speaker is None
    assert sess.base_mood is None


# --------------------------------------------------- 切档不可用：不许静默丢句
class _BrokenAsr:
    """state=warming 且预热必失败的「听」档替身（模拟缺依赖/模型加载失败）。"""

    provider_name = "sensevoice"

    def state(self):
        return "warming"

    async def warmup(self):
        raise RuntimeError("未安装 sherpa-onnx（测试桩）")


@pytest.mark.asyncio
async def test_asr_warmup_failure_keeps_user_choice_and_reports():
    """预热失败 → 保持用户选的档、保留 overrides，只报错（绝不自动换档）。"""
    import asyncio

    from .test_session import make_session

    sess = make_session()
    await sess.services.asr.warmup()
    broken = _BrokenAsr()
    sess.services.asr_for = lambda name: broken
    sess.services.override_menu = MENU
    await sess.on_hello({"type": "session.hello", "protocol": 1,
                         "overrides": {"asr": "sensevoice"}})
    assert sess.asr is broken        # 预热不阻塞握手：先按选择建好
    warn = next(e for e in sess.ws.events
                if e.get("type") == "session.warming" and e.get("state") == "warming")
    assert warn["eta_ms"] == 3000    # 缺省 3s：客户端据此显示「加载中 · 约 N 秒」
    await asyncio.sleep(0.05)        # 等后台预热失败
    # 红线：档位是用户选的（可能付费/有额度），服务端不许替用户换
    assert sess.asr is broken
    assert sess.overrides.get("asr") == "sensevoice"
    errs = [e for e in sess.ws.events
            if e.get("type") == "error" and e.get("code") == "asr"]
    assert errs and "不会自动切换" in errs[-1]["text"]
    failed = [e for e in sess.ws.events
              if e.get("type") == "session.warming" and e.get("state") == "failed"]
    assert failed
