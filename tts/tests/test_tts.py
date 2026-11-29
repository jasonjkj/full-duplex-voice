"""tts 域单测（spec §8.1：链序断言 主败→兜被调→成功；全链失败 → None 不抛；
clean_for_tts 去 Markdown；mood/speed 参数透传 voice_alt）。"""
import asyncio
import json

import pytest

from tts.bff import clean_for_tts, create, stream_synth

pytestmark = pytest.mark.asyncio


def make_engine(chain: dict, active: str):
    return create({"provider": active, "providers": chain})


async def test_chain_order_fallback_success():
    chain = {
        "fake-a": {"type": "fake", "fail": True},
        "fake-b": {"type": "fake"},
        "fake-c": {"type": "fake"},
    }
    eng = make_engine(chain, "fake-a")
    assert [n for n, _, _ in eng.chain] == ["fake-a", "fake-b", "fake-c"]
    data = await eng.synthesize("你好")
    assert data is not None
    a = dict((n, p) for n, p, _ in eng.chain)["fake-a"]
    b = dict((n, p) for n, p, _ in eng.chain)["fake-b"]
    c = dict((n, p) for n, p, _ in eng.chain)["fake-c"]
    assert a.calls == 1 and b.calls == 1 and c.calls == 0  # 主败→兜成，不再往下


async def test_timeout_falls_to_next_ring():
    """病 1 修复双面：慢环超时 → 自动落下一环；结果来自兜底且总耗远小于慢环时长；
    无超时的快环不受影响（反面）。"""
    import time
    eng = make_engine({
        "slow": {"type": "fake", "slow_s": 2, "timeout_s": 0.2},
        "fast": {"type": "fake"},
    }, "slow")
    t = time.time()
    data = await eng.synthesize("你好")
    elapsed = time.time() - t
    assert data is not None and data.startswith(b"\xff\xfb")
    assert elapsed < 1.5  # 0.2s 超时 + 兜底立返，远小于慢环的 2s
    provs = dict((n, p) for n, p, _ in eng.chain)
    assert provs["slow"].calls == 1 and provs["fast"].calls == 1  # 慢环被试、兜环接力

    eng2 = make_engine({"fast": {"type": "fake"}}, "fast")  # 无 timeout 配置
    assert await eng2.synthesize("你好") is not None  # 反面：不超时照常走通


async def test_pipeline_order_under_racing_completion():
    """播放保序保险（「偶然」乱序事故回归）：后句先合成完，发射也必须按句号。
    stub 引擎：句 0 慢、句 1/2 快 → 输出顺序仍 0,1,2。"""
    class StubEngine:
        async def synthesize(self, text: str):
            await asyncio.sleep({"慢句": 0.3, "快句一": 0.01, "快句二": 0.01}[text])
            return text.encode()

    async def sentences():
        for i, t in enumerate(["慢句", "快句一", "快句二"]):
            yield i, t

    out = [(i, d.decode()) async for i, d, _last, _mime in
           stream_synth(StubEngine(), sentences(), lookahead=2)]
    assert [i for i, _ in out] == [0, 1, 2]           # 乱序完成，保序发射
    assert [t for _, t in out] == ["慢句", "快句一", "快句二"]


def test_clean_drops_unspeakable_sentences():
    """纯引号/标点句滤除（「怪声」事故回归）：'"' → 空；含中英文的正常句保留。"""
    assert clean_for_tts('"') == ""              # 裸引号（实测事故文本）
    assert clean_for_tts("……") == ""             # 纯标点
    assert clean_for_tts("*_`#>") == ""          # 纯 Markdown 符号
    assert clean_for_tts("「你好」") == "「你好」"  # 引号包正文：保留
    assert clean_for_tts("Hi!") == "Hi!"


async def test_engine_skips_unspeakable_without_calling_providers():
    """不可读句连 provider 都不该调用（省一次无效网络往返 + 防兜底层合成怪声）。"""
    calls = []

    class Spy:
        type = "spy"
        async def synthesize(self, text):
            calls.append(text)
            return b"audio"

    eng = make_engine({"spy": {"type": "fake"}}, "spy")
    eng.chain = [("spy", Spy(), None)]  # 直接替换链路为探针
    assert await eng.synthesize('"') is None
    assert calls == []                   # 正面：未触达任何 provider
    assert await eng.synthesize("你好") == b"audio"
    assert calls == ["你好"]             # 反面：正常句照常走链


async def test_all_chain_fail_returns_none_no_raise():
    eng = make_engine({"a": {"type": "fake", "fail": True},
                       "b": {"type": "fake", "fail": True}}, "a")
    assert await eng.synthesize("你好") is None  # None 不抛


async def test_fake_never_auto_in_chain():
    eng = create({"provider": "edge-direct",
                  "providers": {"edge-direct": {"type": "edge_tts"},
                                "fake": {"type": "fake"}}})
    assert [n for n, _, _ in eng.chain] == ["edge-direct"]


def test_clean_for_tts_strips_markdown():
    assert clean_for_tts("**加粗** `代码` #标题 >引用_斜体_") == "加粗 代码 标题 引用斜体"
    assert clean_for_tts("  正常文本。 ") == "正常文本。"
    assert clean_for_tts("*`#>") == ""


def test_clean_strips_emoji_and_kaomoji():
    """表情不再被念出来（2026-11-02 事故回归）：emoji / 颜文字 / ASCII 表情全剥。"""
    assert clean_for_tts("好呀😏", strip_tags=True) == "好呀"
    assert clean_for_tts("👨‍👩‍👧‍👦") == ""                 # ZWJ 组合 + 整句只有表情
    assert clean_for_tts("今天好开心(￣▽￣)", strip_tags=True) == "今天好开心"
    assert clean_for_tts("(ノ﹏ヽ)") == ""                     # 纯颜文字句
    assert clean_for_tts("好呀^_^", strip_tags=True) == "好呀"
    assert clean_for_tts("还行:)", strip_tags=True) == "还行"
    assert clean_for_tts("笑死XD", strip_tags=True) == "笑死"


def test_clean_drops_action_blocks():
    """`【…】` 是动作/神态协议，整段不念；里面放动作或颜文字都一样（2026-11-08）。"""
    assert clean_for_tts("【晃着脚尖凑过来】亲亲的待办就剩这一件了。") == "亲亲的待办就剩这一件了。"
    assert clean_for_tts("亲亲【笑】在这儿呢") == "亲亲在这儿呢"
    assert clean_for_tts("【晃着脚尖】") == ""
    assert clean_for_tts("【(￣▽￣)】") == ""
    assert clean_for_tts("好呀【晃着脚尖") == "好呀"


def test_clean_drops_orphan_quotes_from_sentence_cut():
    """切句切在引号里留下的残片（2026-11-08 讲笑话实测）：句首闭引号 / 句尾开引号剥掉。

    合法的成对引号（`「你好」`、句首开引号 `“哥们儿！`）不碰；半角 `"` 不认（无法区分开闭）。
    """
    assert clean_for_tts("” 那朋友一愣，然后结结巴巴地说：") == "那朋友一愣，然后结结巴巴地说："
    assert clean_for_tts("他说：“") == "他说："
    assert clean_for_tts("「你好」") == "「你好」"
    assert clean_for_tts("“哥们儿！") == "“哥们儿！"
    assert clean_for_tts('"Hello"') == '"Hello"'


def test_clean_collapses_gap_left_by_removal():
    """剥掉 emoji/引号后留下的空白与孤立标点一并收拾（`” ，有没有` → `有没有`）。"""
    assert clean_for_tts("好呀😋 ，亲亲") == "好呀，亲亲"
    assert clean_for_tts("好呀， 亲亲") == "好呀， 亲亲"      # 没剥过 → 不动
    assert clean_for_tts("” ，有没有甜到你呀") == "有没有甜到你呀"
    assert clean_for_tts("亲亲【笑】 ，回来啦") == "亲亲，回来啦"
    assert clean_for_tts("亲亲😼 给你讲个笑话") == "亲亲 给你讲个笑话"  # 中文间空白无害，保留


def test_clean_drops_edge_parens_from_cut_narration():
    """括号旁白被切句切成两半时，段首/段尾孤立括号不念，内容照念（2026-11-08 实测）。"""
    assert clean_for_tts("其实是它自己太傲娇啦）") == "其实是它自己太傲娇啦"
    assert clean_for_tts("（偷偷说，其实是它自己太傲娇啦）") == "偷偷说，其实是它自己太傲娇啦"
    assert clean_for_tts("明天（周一）见") == "明天（周一）见"      # 段中括号不动
    assert clean_for_tts("（笑）") == "笑"                          # 整段只有括号旁白


def test_clean_drops_leading_paren_actions():
    """模型违约写的句首括号动作整组不念（2026-11-13 实测：`（轻轻嗯一声）要不要…`）。"""
    assert clean_for_tts("（轻轻嗯一声）要不要我陪你待着？") == "要不要我陪你待着？"
    assert clean_for_tts("（轻轻应）那我再给你讲一个？") == "那我再给你讲一个？"
    assert clean_for_tts("好呀（笑）") == "好呀"
    assert clean_for_tts("（轻轻嗯一声") == ""        # 流式截断的未闭合动作
    assert clean_for_tts("（偷偷说，其实是它自己太傲娇啦）") == "偷偷说，其实是它自己太傲娇啦"


def test_clean_strips_emoticon_tokens_but_keeps_notes():
    """微信表情词/附件占位词剥掉；正文里的 [注1]、[重点] 不误伤。"""
    assert clean_for_tts("那我给你发个[微笑]吧", strip_tags=True) == "那我给你发个吧"
    assert clean_for_tts("[捂脸] 太好笑了", strip_tags=True) == "太好笑了"
    assert clean_for_tts("发你个[GIF][图片]", strip_tags=True) == "发你个"
    assert clean_for_tts("见[注1]的说明", strip_tags=True) == "见[注1]的说明"
    assert clean_for_tts("明天[重点]九点", strip_tags=True) == "明天[重点]九点"


def test_clean_strips_media_links_and_urls():
    """GIF/图片链接与裸 URL 不进 TTS（字幕仍保留原文，这里只管朗读）。"""
    assert clean_for_tts("看图！![cat](https://x/y.gif)", strip_tags=True) == "看图！"
    assert clean_for_tts("链接 https://x/y.gif 在这", strip_tags=True) == "链接 在这"
    assert clean_for_tts("看[点这里](https://x)吧", strip_tags=True) == "看点这里吧"
    assert clean_for_tts("**MEDIA:/tmp/a.gif**", strip_tags=True) == ""
async def test_stream_synth_order_with_lookahead():
    eng = make_engine({"fake": {"type": "fake"}}, "fake")

    async def sentences():
        for i, t in enumerate(["第一句。", "第二句。", "第三句。"]):
            yield i, t

    got = [(i, d is not None, last) async for i, d, last, _mime
           in stream_synth(eng, sentences(), lookahead=1)]
    assert [i for i, _, _ in got] == [0, 1, 2]
    assert all(ok for _, ok, _ in got)
    # 整句路径：每句只有一帧，last 恒 True（A 档老行为不变）
    assert all(last for _, _, last in got)


async def test_chain_status_no_key():
    eng = make_engine({"fake": {"type": "fake"}}, "fake")
    st = eng.chain_status()
    assert st["active"] == "fake" and st["chain"][0]["available"] is True
    assert "key" not in str(st).lower()


def test_unknown_provider_fails_closed():
    with pytest.raises(ValueError, match="nope"):
        make_engine({"fake": {"type": "fake"}}, "nope")


# ---------------------------------------------------------------- A 档可用性保底

async def test_a_tier_never_borrows_b_tier_streaming():
    """A 档（active=edge-direct）链上即使挂着 B 档环，也不许偷偷用 B 档的流式。

    否则「配的是免费档，烧的是付费额度、出的是付费档的音」，A/B 对比直接失真。
    """
    eng = make_engine({
        "edge-direct": {"type": "edge_tts"},
        "volc-plan-tts": {"type": "volc_plan_tts", "stream": True, "api_key": "k"},
    }, "edge-direct")
    assert eng.active_name == "edge-direct"
    assert eng.can_stream() is False  # 只认 active 环自己的能力


async def test_stream_sentence_without_capability_yields_one_whole_piece():
    """无流式能力 → stream_sentence 退化成「整句产出一段」，下游无需分支。"""
    eng = make_engine({"fake": {"type": "fake"}}, "fake")
    pieces = [c async for c in eng.stream_sentence("你好，主人。")]
    assert len(pieces) == 1
    assert pieces[0].startswith(b"\xff\xfb")


async def test_b_tier_streaming_is_used_only_when_active():
    """对照：active 自己有流式能力时，can_stream 才为 True。"""
    eng = make_engine({
        "volc-plan-tts": {"type": "volc_plan_tts", "stream": True, "api_key": "k"},
    }, "volc-plan-tts")
    assert eng.can_stream() is True
    # 关掉开关 → 立即回到整句（一键回落）
    eng2 = make_engine({
        "volc-plan-tts": {"type": "volc_plan_tts", "stream": False, "api_key": "k"},
    }, "volc-plan-tts")
    assert eng2.can_stream() is False


# ---------------------------------------------------------------- 框架性：可切换 / 自动判断 / 可插拔

async def test_streaming_is_auto_by_default_no_config_needed():
    """**支持就流式，不用配**：整份 config 完全不写 stream 键也要走流式。

    这是主人要的默认行为——「支持就流式 优先流式」，
    而不是「默认整句、想要流式还得专门去开开关」。
    """
    eng = make_engine({"volc-plan-tts": {"type": "volc_plan_tts", "api_key": "k"}},
                      "volc-plan-tts")
    r = eng.stream_resolution
    assert r.use_stream is True
    assert r.policy.value == "auto"
    assert r.capability.value == "stream"
    assert r.mismatch is False


async def test_streaming_switch_is_hot_configurable_three_ways():
    """同一 provider，只改 config 一个键就能在 流式/整句 之间切三档。"""
    entry = {"type": "fake", "streaming": True}
    auto = make_engine({"x": dict(entry)}, "x")
    off = make_engine({"x": dict(entry, stream="off")}, "x")
    on = make_engine({"x": dict(entry, stream="on")}, "x")
    assert auto.can_stream() is True
    assert off.can_stream() is False      # 应急退回整句，代码零改动
    assert on.can_stream() is True


async def test_incapable_provider_degrades_silently_under_auto():
    """无流式能力的 provider（A 档 edge/voice-alt/whisper）在 auto 下安静走整句。"""
    eng = make_engine({"fake": {"type": "fake", "stream": False}}, "fake")
    r = eng.stream_resolution
    assert r.use_stream is False
    assert r.mismatch is False            # 不是配置错误，不打告警
    pieces = [c async for c in eng.stream_sentence("你好，主人。")]
    assert len(pieces) == 1               # 下游契约不变：整句 = 一段


async def test_force_stream_on_incapable_flags_mismatch_not_crash():
    """配置要求流式但 provider 没实现：不崩、降级整句、但必须可观测（mismatch）。"""
    eng = make_engine({"fake": {"type": "fake", "stream": "on", "streaming": False}}, "fake")
    assert eng.can_stream() is False
    assert eng.stream_resolution.mismatch is True


async def test_streaming_provider_yields_multiple_pieces_with_last_flag():
    """有流式能力 → 真的走流式路径（多片），且 pipeline 正确标 last。"""
    eng = make_engine({"x": {"type": "fake", "streaming": True, "stream_pieces": 4}}, "x")
    assert eng.can_stream() is True
    pieces = [c async for c in eng.stream_sentence("你好，主人。今天天气不错。")]
    assert len(pieces) >= 2

    async def sentences():
        yield 0, "你好，主人。"

    got = [(i, last) async for i, _data, last, _mime in stream_synth(eng, sentences())]
    assert got[-1] == (0, True)               # 最后一片必须标 last
    assert any(last is False for _, last in got)   # 前面必须有非 last 片


async def test_provider_table_is_auto_discovered_from_directory():
    """**可插拔**：providers/ 里的文件自动注册为可用 type，引擎不需要硬编码表。

    这里验证「目录里有的都能解析到模块」，即新增 provider = 丢一个文件进去。
    """
    from tts.core.engine import _discover_provider_modules, _resolve_module
    discovered = _discover_provider_modules()
    # 目录里实际存在的实现都要能解析
    for stem in ("volc_plan_tts", "edge_direct", "fake"):
        assert stem in discovered, f"{stem} 未被自动发现"
    # type 三种写法都要解析到同一模块
    assert _resolve_module("volc_plan_tts") == "volc_plan_tts"
    assert _resolve_module("volc-plan-tts") == "volc_plan_tts"
    # 历史命名仍走兼容表
    assert _resolve_module("edge_tts") == "edge_direct"


async def test_unknown_type_fails_closed_with_actionable_message():
    """解析不到实现 → fail-closed，报错要说清「该往哪放文件」。"""
    with pytest.raises(ValueError, match="无实现"):
        make_engine({"x": {"type": "no_such_type"}}, "x")


async def test_chain_status_exposes_capability_and_resolution():
    """health 要能回答「会不会流式 / 这次走不走 / 为什么」，且不含 key。"""
    eng = make_engine({
        "volc-plan-tts": {"type": "volc_plan_tts", "api_key": "SECRET-KEY"},
        "edge-direct": {"type": "edge_tts"},
    }, "volc-plan-tts")
    st = eng.chain_status()
    assert st["stream"]["use_stream"] is True
    assert st["stream"]["policy"] == "auto"
    rings = {r["name"]: r for r in st["chain"]}
    assert rings["volc-plan-tts"]["streaming"] is True      # 能力
    assert rings["edge-direct"]["streaming"] is False
    assert rings["volc-plan-tts"]["active"] is True
    blob = str(st)
    assert "SECRET-KEY" not in blob                          # 红线：health 不泄 key



# ---------------------------------------------------------------- B 档：火山 Agent Plan TTS

def test_volc_plan_tts_scanner_joins_cross_chunk_objects():
    """JSON 对象被拆到两个 chunk 也要能配平并拼回整段音频。"""
    import base64
    from tts.providers.volc_plan_tts import JsonObjectScanner, _decode_audio

    audio = base64.b64encode(b"ID3fake-mp3").decode()
    part1 = '{"code":0,"data":"' + audio[:7]
    part2 = audio[7:] + '"}{"code":20000000,"message":"ok"}'
    scanner = JsonObjectScanner()
    objs = scanner.feed(part1) + scanner.feed(part2)
    assert len(objs) == 2
    assert _decode_audio(objs) == b"ID3fake-mp3"


def test_volc_plan_tts_error_code_raises():
    from tts.providers.volc_plan_tts import _decode_audio

    with pytest.raises(RuntimeError, match="45000000"):
        _decode_audio([{"code": 45000000, "message": "speaker permission denied"}])


async def test_volc_plan_tts_missing_key_fails_closed():
    from tts.providers.volc_plan_tts import create as create_volc

    with pytest.raises(RuntimeError, match="api_key"):
        await create_volc({"api_key": ""}).synthesize("你好")


# ------------------------------------------------------------------ 产出格式契约
# 下行帧头的 mime 决定播放器怎么解这段音频。格式必须跟「实际产出那一环」走，
# 不能图省事按 active 环的声明发——落到格式不同的兜底环时，那等于让播放器
# 按错误的格式去解，解出来是一串噪音（且极难排查：听起来像「音质坏了」）。

def test_volc_mime_tracks_config_format():
    """config 的 format/sample_rate 决定 volc provider 声明的产出格式。

    pcm 必须把 rate 参数带进 mime：播放器靠它建 AudioBuffer，猜错采样率 = 变调。
    """
    from tts.providers.volc_plan_tts import create as create_volc

    assert create_volc({"format": "mp3", "sample_rate": 24000}).MIME == "audio/mpeg"
    assert create_volc({"format": "pcm", "sample_rate": 24000}).MIME == \
        "audio/pcm;rate=24000;bits=16;ch=1"
    assert create_volc({"format": "pcm", "sample_rate": 16000}).MIME == \
        "audio/pcm;rate=16000;bits=16;ch=1"
    assert create_volc({"format": "wav"}).MIME == "audio/wav"


async def test_mime_reports_the_ring_that_actually_produced_audio():
    """mime 报**实际产出那一环**的格式，不是 active 环的格式。

    场景：active 环出 pcm，兜底环出 mp3。active 挂了落兜底，此时必须报 mp3；
    若照 active 的声明报 pcm，播放器会拿 mp3 的字节当 s16le 采样播 → 一片噪音。
    """
    eng = make_engine({"x": {"type": "fake"}, "y": {"type": "fake"}}, "x")
    eng.chain[0][1].MIME = "audio/pcm;rate=24000;bits=16;ch=1"   # active：pcm
    eng.chain[1][1].MIME = "audio/mpeg"                          # 兜底：mp3

    data, mime = await eng.synthesize_ex("你好")
    assert data is not None and mime.startswith("audio/pcm")     # active 正常 → pcm

    eng.chain[0][1].fail = True                                  # active 挂掉
    data, mime = await eng.synthesize_ex("你好")
    assert data is not None and mime == "audio/mpeg"             # 落兜底 → 报 mp3


async def test_speaker_override_only_goes_to_capable_rings():
    """按连接换音色：只投给**声明了 SPEAKER 能力**的环。

    兜底环不认 speaker（edge / voice-alt 就是这样），硬塞会 TypeError 被当成
    链环失败 —— 反而丢音。所以没能力的环必须静默忽略，不许报错。
    """
    eng = make_engine({
        "a": {"type": "fake", "speaker_capable": True, "fail": True},
        "b": {"type": "fake"},
    }, "a")
    data, _mime = await eng.synthesize_ex("你好", base_speaker="zh_female_vv_uranus_bigtts")
    assert data is not None                       # a 挂了照常落 b，不被 speaker 拖死
    provs = dict((n, p) for n, p, _ in eng.chain)
    assert provs["a"].speakers == ["zh_female_vv_uranus_bigtts"]
    assert provs["b"].speakers == [None]          # 没能力的环收不到，也不会报错


async def test_speaker_not_passed_when_not_overridden():
    """不传 base_speaker → 各环都收不到（缺省行为与改造前一致）。"""
    eng = make_engine({"a": {"type": "fake", "speaker_capable": True}}, "a")
    await eng.synthesize_ex("你好")
    assert dict((n, p) for n, p, _ in eng.chain)["a"].speakers == [None]


async def test_pipeline_carries_mime_through_both_paths():
    """pipeline 把 mime 一路带到下游（流式分片 / 整句 两条路都要带）。"""
    async def sentences():
        yield 0, "你好，主人。"

    # 整句路径
    eng = make_engine({"x": {"type": "fake"}}, "x")
    eng.chain[0][1].MIME = "audio/pcm;rate=24000;bits=16;ch=1"
    got = [(d is not None, m) async for _i, d, _last, m
           in stream_synth(eng, sentences())]
    assert got == [(True, "audio/pcm;rate=24000;bits=16;ch=1")]

    # 流式分片路径：每一片都要带上格式
    eng2 = make_engine({"x": {"type": "fake", "streaming": True, "stream_pieces": 3}}, "x")
    eng2.chain[0][1].MIME = "audio/pcm;rate=16000;bits=16;ch=1"
    got2 = [(d is not None, m) async for _i, d, _last, m
            in stream_synth(eng2, sentences())]
    assert len(got2) >= 2
    assert all(m == "audio/pcm;rate=16000;bits=16;ch=1" for _d, m in got2)


async def test_stream_fails_after_emitting_must_not_replay_whole_sentence():
    """流式先吐了几片再失败：**不许**再兜整句从头合成。

    反例症状（2026-11-11 复现）：同一句「读到一半又从头读一遍」。字幕按句号去重、
    不会重复下发，所以用户看到的就是「文本没变、声音读两遍」。
    """
    class Flaky:
        STREAMING = True
        MIME = "audio/pcm"
        EMOTION = False

        async def stream_sentence(self, text, **kw):
            yield b"A"
            yield b"B"
            raise RuntimeError("mid-stream fail")

        async def synthesize(self, text, **kw):
            return b"WHOLE"

    eng = make_engine({"x": {"type": "fake", "streaming": True}}, "x")
    eng.chain[0] = ("x", Flaky(), 20)   # 替换链首环：已有产出后必炸

    async def sentences():
        yield 0, "你好，主人。"

    got = [(d, last) async for _i, d, last, _m in stream_synth(eng, sentences())]
    assert b"WHOLE" not in [d for d, _ in got], "已经出声的句子不得从头再念一遍"
    assert got[-1][1] is True, "截断也必须补 last=True，否则客户端一直认为还在收"


async def test_stream_success_must_not_also_synthesize_whole():
    """流式成功出完 → **只发流式那几片**，不许再整句合成一遍。

    2026-11-11 回归：`stream_sentence_ex` 的 `else: if n: return` 被删掉后，
    每句都变成「流式一遍 + 整句一遍」，用户听到的每个回答都播两遍。
    """
    class Ok:
        STREAMING = True
        MIME = "audio/pcm"
        EMOTION = False

        async def stream_sentence(self, text, **kw):
            yield b"A"
            yield b"B"

        async def synthesize(self, text, **kw):
            return b"WHOLE"

    eng = make_engine({"x": {"type": "fake", "streaming": True}}, "x")
    eng.chain[0] = ("x", Ok(), 20)

    async def sentences():
        yield 0, "你好，主人。"

    got = [d async for _i, d, _last, _m in stream_synth(eng, sentences())]
    assert got == [b"A", b"B"], "流式成功就到此为止，整句兜底不得再跑"


async def test_pipeline_tolerates_engine_without_mime_api():
    """老 engine（只有 synthesize/stream_sentence）不炸，退化成缺省格式 mp3。

    框架承诺 4「无能力不崩」：格式是新增能力，不该让老调用方/单测 stub 挂掉。
    """
    class StubOldEngine:
        async def synthesize(self, text: str):
            return text.encode()

    async def sentences():
        yield 0, "老引擎"

    got = [(d, m) async for _i, d, _last, m
           in stream_synth(StubOldEngine(), sentences())]
    assert got == [("老引擎".encode("utf-8"), "audio/mpeg")]


async def test_section_override_only_goes_to_capable_rings():
    """跨句段落 id：只投给**声明了 SECTION 能力**的环（火山 section_id）。

    兜底环（edge / voice-alt / MiMo）没有这个概念，硬塞会 TypeError 被当成
    链环失败 —— 反而丢音，所以没能力的环静默忽略。
    """
    eng = make_engine({
        "a": {"type": "fake", "section_capable": True, "fail": True},
        "b": {"type": "fake"},
    }, "a")
    data, _mime = await eng.synthesize_ex("你好", base_section="s-1-u7")
    assert data is not None                       # a 挂了照常落 b，不被 section 拖死
    provs = dict((n, p) for n, p, _ in eng.chain)
    assert provs["a"].sections == ["s-1-u7"]
    assert provs["b"].sections == [None]          # 没能力的环收不到，也不会报错


async def test_section_not_passed_when_absent():
    """不传 base_section → 各环都收不到（缺省行为与改造前一致）。"""
    eng = make_engine({"a": {"type": "fake", "section_capable": True}}, "a")
    await eng.synthesize_ex("你好")
    assert dict((n, p) for n, p, _ in eng.chain)["a"].sections == [None]


async def test_pipeline_carries_section_through_both_paths():
    """pipeline 把 base_section 带到 provider（整句 / 流式两条路都要带）。"""
    async def sentences():
        yield 0, "你好，主人。"

    eng = make_engine({"a": {"type": "fake", "section_capable": True}}, "a")
    [x async for x in stream_synth(eng, sentences(), base_section="s-1-u1")]
    assert eng.chain[0][1].sections == ["s-1-u1"]

    eng2 = make_engine({"a": {"type": "fake", "section_capable": True,
                              "streaming": True}}, "a")
    [x async for x in stream_synth(eng2, sentences(), base_section="s-1-u2")]
    assert eng2.chain[0][1].sections == ["s-1-u2"]


def test_volc_section_id_injected_only_when_given():
    """section_id 只在带了 section 时出现；不带时请求体与改造前逐字节一致。

    （框架承诺 8：新增参数不许改变缺省行为。）
    """
    from tts.providers.volc_plan_tts import VolcPlanTtsProvider

    prov = VolcPlanTtsProvider({"api_key": "k"})
    plain = json.loads(prov._payload("你好")["req_params"]["additions"])
    assert plain == {"disable_markdown_filter": True}
    assert "section_id" not in plain

    with_sec = json.loads(
        prov._payload("你好", section="s-1-u1")["req_params"]["additions"])
    assert with_sec["section_id"] == "s-1-u1"
    assert with_sec["disable_markdown_filter"] is True   # 原有 additions 不被覆盖

    # additions 写成 JSON 字符串时同样能注入（两种配置写法都要能吃下）
    str_cfg = VolcPlanTtsProvider(
        {"api_key": "k", "additions": '{"disable_markdown_filter": true}'})
    assert json.loads(str_cfg._payload("嗨", section="s-2")["req_params"]["additions"]) \
        == {"disable_markdown_filter": True, "section_id": "s-2"}


def test_mid_action_paren_is_silent():
    """括号旁白统一不念（2026-11-16 拍板）：段中只剥动作词表命中的，正文括号必须保留。

    火山那侧的括号过滤已关（config `max_length_to_filter_parenthesis: 0`），
    否则它会按「≤100 字」一刀切，把 `（周一）` 一起吞掉，A/B 档也不一致。
    """
    assert clean_for_tts("你好呀（轻笑）今天怎么样") == "你好呀今天怎么样"
    assert clean_for_tts("这件事（叹了口气）真难办") == "这件事真难办"
    # 长度相同、语义完全不同的正文括号：不许按长度一刀切
    assert clean_for_tts("明天（周一）见") == "明天（周一）见"
    assert clean_for_tts("会议（2026年）改期") == "会议（2026年）改期"
    assert clean_for_tts("讲个（笑话）听听") == "讲个（笑话）听听"


def test_volc_loudness_and_pitch_only_when_nonzero():
    """loudness_rate / post_process.pitch：缺省 0 = **不发**，payload 与改造前一致。

    配了才落到 `audio_params.loudness_rate` / `additions.post_process.pitch`
    （本链路没有 pitch_rate，音调只能走 post_process）。
    """
    from tts.providers.volc_plan_tts import VolcPlanTtsProvider

    plain = VolcPlanTtsProvider({"api_key": "k"})._payload("你好")["req_params"]
    assert plain["audio_params"] == {"format": "mp3", "sample_rate": 24000,
                                     "speech_rate": 0}
    assert "post_process" not in json.loads(plain["additions"])

    tuned = VolcPlanTtsProvider({"api_key": "k", "loudness_rate": 20,
                                 "post_process": {"pitch": -3}})
    rp = tuned._payload("你好")["req_params"]
    assert rp["audio_params"]["loudness_rate"] == 20
    assert json.loads(rp["additions"])["post_process"] == {"pitch": -3}
    assert json.loads(rp["additions"])["disable_markdown_filter"] is True



def test_spare_ring_missing_key_is_skipped_not_fatal():
    """2026-11-27：备用环缺密钥（mimo_tts 的 ${MIMO_API_KEY} 空）不许拖死整机。

    默认档是免费的 edge-direct，却因「不推荐、第三环兜底」的付费 provider 没配 key
    导致 TTS 装配整体失败 → 换机器/公开仓默认配置直接起不来。
    口径：**备用环跳过 + 告警，现役环仍 fail-closed**（见下一条）。
    """
    eng = create({
        "provider": "edge-direct",
        "providers": {
            "edge-direct": {"type": "fake"},
            "mimo_tts": {"type": "mimo_tts", "api_key": ""},
        },
    })
    assert [n for n, _, _ in eng.chain] == ["edge-direct"]
    assert "mimo_tts" in eng.skipped_chain
    assert eng.chain_status()["skipped"].keys() == {"mimo_tts"}
    assert eng.chain_status()["active"] == "edge-direct"


def test_active_ring_missing_key_still_fail_closed():
    """反面：现役环装配不起来必须硬报错，不许静默换成备用环（红线：档位是用户的选择）。"""
    with pytest.raises(ValueError, match="mimo_tts 缺 api_key"):
        create({
            "provider": "mimo_tts",
            "providers": {
                "mimo_tts": {"type": "mimo_tts", "api_key": ""},
                "edge-direct": {"type": "fake"},
            },
        })


async def test_fallback_ring_success_logs_one_line(capsys):
    """落到兜底环成功 → 必须留一行日志（兜底环可能是付费档，事后对账用；不改链序）。"""
    eng = create({
        "provider": "fake-a",
        "providers": {"fake-a": {"type": "fake", "fail": True}, "fake-b": {"type": "fake"}},
    })
    data, _mime = await eng.synthesize_ex("你好")
    assert data
    out = capsys.readouterr().out
    assert "兜底环 fake-b 接手" in out


async def test_active_ring_success_does_not_log_fallback(capsys):
    """现役环自己成功时不打这行（否则每句都刷，日志噪音）。"""
    eng = create({
        "provider": "fake-b",
        "providers": {"fake-b": {"type": "fake"}, "fake-c": {"type": "fake"}},
    })
    assert await eng.synthesize_ex("你好")
    assert "兜底环" not in capsys.readouterr().out
