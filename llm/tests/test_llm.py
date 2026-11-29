"""llm 域单测（spec §8.1：SSE 解析多行/半行/心跳/[DONE]/非 200/timeout；
分句器双面；注册表 fail-closed；${ENV} 缺失报变量名）。"""
import json

import pytest
from aiohttp import web

from llm.bff import create
from llm.core.engine import LlmEngine
from llm.core.errors import ContextOverflowError
from llm.core.persona import PROFILE_DIR, build_messages, persona_text
from llm.core.splitter import SentenceSplitter, split_sentences
from llm.core.sse import SseParser
from llm.providers.openai_chat_sse import LlmError, OpenAISSEProvider

pytestmark = pytest.mark.asyncio


# ---- SSE 解析 ----
def test_sse_multiline_single_chunk():
    p = SseParser()
    out = p.feed('data: {"a":1}\n\ndata: {"b":2}\n\n')
    assert out == ['{"a":1}', '{"b":2}']


def test_sse_half_line_across_chunks():
    p = SseParser()
    assert p.feed('data: {"a"') == []
    assert p.feed(':1}\n') == ['{"a":1}']
    assert p.flush() == []


def test_sse_heartbeat_and_blank_ignored():
    p = SseParser()
    out = p.feed(': heartbeat\n\nevent: message\ndata: {"x":1}\n')
    assert out == ['{"x":1}']


def test_sse_done_terminates():
    p = SseParser()
    out = p.feed('data: {"a":1}\ndata: [DONE]\ndata: {"b":2}\n')
    assert out == ['{"a":1}']
    assert p.finished
    assert p.feed('data: {"c":3}\n') == []


# ---- provider 非 200 / timeout（本地 aiohttp，offline）----
async def _serve(handler):
    app = web.Application()
    app.router.add_post("/v1/chat/completions", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1] if isinstance(runner.addresses[0], tuple) else site._server.sockets[0].getsockname()[1]
    return runner, f"http://127.0.0.1:{port}/v1/chat/completions"


async def test_provider_non_200_raises():
    async def handler(request):
        return web.json_response({"error": "bad key"}, status=401)
    runner, url = await _serve(handler)
    try:
        prov = OpenAISSEProvider({"base_url": url, "api_key": "k", "model": "m", "timeout_s": 5})
        with pytest.raises(LlmError, match="401"):
            async for _ in prov.stream([{"role": "user", "content": "hi"}]):
                pass
        await prov.close()
    finally:
        await runner.cleanup()


async def test_provider_streams_deltas_and_done():
    async def handler(request):
        resp = web.StreamResponse()
        resp.content_type = "text/event-stream"
        await resp.prepare(request)
        for piece in ("你好", "主人", "。"):
            await resp.write(f'data: {json.dumps({"choices": [{"delta": {"content": piece}}]})}\n\n'.encode())
        await resp.write(b": heartbeat\n\n")
        await resp.write(b"data: [DONE]\n\n")
        await resp.write_eof()
        return resp
    runner, url = await _serve(handler)
    try:
        prov = OpenAISSEProvider({"base_url": url, "api_key": "k", "model": "m", "timeout_s": 5})
        got = [p async for p in prov.stream([{"role": "user", "content": "hi"}])]
        assert got == ["你好", "主人", "。"]
        await prov.close()
    finally:
        await runner.cleanup()


async def test_provider_timeout():
    import asyncio

    async def handler(request):
        await asyncio.sleep(5)
        return web.json_response({})
    runner, url = await _serve(handler)
    try:
        prov = OpenAISSEProvider({"base_url": url, "api_key": "k", "model": "m", "timeout_s": 0.2})
        with pytest.raises(LlmError, match="超时"):
            async for _ in prov.stream([{"role": "user", "content": "hi"}]):
                pass
        await prov.close()
    finally:
        await runner.cleanup()


# ---- 分句器（双面）----
def test_split_on_delimiters():
    out, rest = split_sentences("你好。今天天气不错！剩下的")
    assert out == ["你好。", "今天天气不错！"]
    assert rest == "剩下的"


def test_short_fragment_merges_into_next_sentence():
    # "嗯。" 不足 min_chars=3 → 不单独吐，并入下一句（demo 语义）
    out, rest = split_sentences("嗯。下一句比较长，可以切。")
    assert out == ["嗯。下一句比较长，可以切。"]
    assert rest == ""
    # 只有短碎片且无下文：non-final 不吐，final flush 吐
    out2, rest2 = split_sentences("嗯。", final=False)
    assert out2 == [] and rest2 == "嗯。"
    out3, _ = split_sentences("嗯。", final=True)
    assert out3 == ["嗯。"]


def test_hard_wrap_at_comma():
    buf = "这是一个特别特别长没有标点的句子，中间有个逗号可以切，后面还有"
    out, rest = split_sentences(buf)
    assert out == ["这是一个特别特别长没有标点的句子，"]
    assert rest == "中间有个逗号可以切，后面还有"


def test_newline_folds_instead_of_splitting():
    """换行不是句界（2026-11-08）：折成逗号，不许切出「亲亲」这种超短句。"""
    out, rest = split_sentences("亲亲\n当然想啦\n满脑子都是你呢", final=True)
    assert out == ["亲亲，当然想啦，满脑子都是你呢"]
    assert rest == ""


def test_newline_after_punctuation_is_dropped():
    """换行前一字已是标点 → 直接删，不叠加成「～，」。"""
    out, _ = split_sentences("好呀～\n亲亲想聊点什么", final=True)
    assert out == ["好呀～亲亲想聊点什么"]
    out2, _ = split_sentences("先这样。\n\n再说吧", final=True)
    assert out2 == ["先这样。", "再说吧"]  # 连续换行只当一次，且不产生空段


def test_newline_after_colon_is_not_doubled():
    """`：\n“` 不能折成「：，」（讲笑话实测：引号对白前面挂着冒号）。

    末尾孤立的 `”` 会被切成独立段，但 `clean_for_tts` 会把它剥成空串跳过，
    所以这里只钉住「冒号后不许凭空多出逗号」这一条。
    """
    out, _ = split_sentences("老板忍不住问：\n“你到底要啥呀？”", final=True)
    assert out[0] == "老板忍不住问：“你到底要啥呀？"
    assert "：，" not in "".join(out)


def test_newline_after_action_block_leaves_no_leading_comma():
    """`【动作】\\n台词`：折叠不能留下句首逗号（动作块会被 clean 剥掉）。"""
    out, _ = split_sentences("【晃着小爪子扑过来】\n回来啦～", final=True)
    assert out == ["【晃着小爪子扑过来】回来啦～"]


def test_newline_fold_across_deltas():
    """流式：换行落在一个 delta 末尾，也要能折叠（折叠对整段幂等，无需额外状态）。"""
    sp = SentenceSplitter()
    assert sp.feed("亲亲\n") == []
    assert sp.feed("当然想啦") == []
    assert sp.final() == ["亲亲，当然想啦"]


def test_hard_wrap_does_not_split_action_block():
    """动作块内部逗号不得成为强切点（违约兜底）：整段不切，交给 clean 剥。"""
    buf = "亲亲【指尖轻轻蹭过你的脸颊，眼睛弯成月牙，嘴角忍不住往上翘】我们出门吧"
    out, rest = split_sentences(buf, final=True)
    assert out == [buf] and rest == ""


def test_hard_wrap_does_not_split_paren_narration():
    """`（…）` 里的逗号同样不得成为强切点（模型会违约写括号动作）。"""
    buf = "亲亲（指尖轻轻蹭过你的脸颊，眼睛弯成月牙，嘴角忍不住往上翘）我们出门吧"
    out, rest = split_sentences(buf, final=True)
    assert out == [buf] and rest == ""


def test_final_flush_empty_tail():
    out, rest = split_sentences("完整句。", final=True)
    assert out == ["完整句。"] and rest == ""


def test_incremental_feed_and_final():
    sp = SentenceSplitter()
    assert sp.feed("你好，主") == []
    assert sp.feed("人。今天") == ["你好，主人。"]
    assert sp.feed("真不错啊今天") == []
    assert sp.final() == ["今天真不错啊今天"]  # 与上次残留 "今天" 拼接


# ---- 注册表 fail-closed / ${ENV} ----
def test_unknown_provider_fails_closed():
    with pytest.raises(ValueError, match="nope"):
        create({"provider": "nope", "providers": {"fake": {}}})


def test_env_missing_reports_var_name(tmp_path, monkeypatch):
    from common import env
    monkeypatch.delenv("MISSING_TEST_KEY", raising=False)
    cfg = {
        "vad": {"provider": "energy", "providers": {"energy": {}}},
        "asr": {"provider": "fake", "providers": {"fake": {}}},
        "llm": {"provider": "ark",
                "providers": {"ark": {"type": "openai_chat_sse", "api_key": "${MISSING_TEST_KEY}"}}},
        "tts": {"provider": "fake", "providers": {"fake": {}}},
    }
    import yaml
    p = tmp_path / "c.yaml"
    p.write_text(yaml.safe_dump(cfg, allow_unicode=True), encoding="utf-8")
    with pytest.raises(env.ConfigError, match="MISSING_TEST_KEY"):
        env.load_config(p)


def test_fake_engine_stream_and_persona():
    eng = create({"provider": "fake", "history_turns": 20,
                  "persona": {"inject": "client", "system_prompt": "你是知秋。"},
                  "providers": {"fake": {"reply": "收到。"}}})
    assert eng.persona() == "你是知秋。"
    msgs = eng.build_messages([{"role": "user", "content": "hi"}])
    assert msgs[0] == {"role": "system", "content": "你是知秋。"}
    assert msgs[1]["role"] == "user"


def test_persona_inject_server_returns_empty():
    cfg = {"persona": {"inject": "server", "system_prompt": "x"}}
    assert persona_text(cfg) == ""
    assert build_messages(cfg, [{"role": "user", "content": "a"}])[0]["role"] == "user"


def _cfg(**over):
    cfg = {
        "provider": "custom",
        "history_turns": 20,
        "persona": {"inject": "client", "system_prompt": "你是知秋"},
        "providers": {
            "custom": {"type": "fake", "reply": "好"},
            "fake": {"type": "fake", "reply": "好"},
        },
    }
    cfg.update(over)
    return cfg


def test_engine_resolves_custom_name_by_type():
    eng = LlmEngine(_cfg())
    assert eng.provider_name == "custom"


def test_engine_hyphen_type_matches_underscore_file():
    cfg = _cfg()
    cfg["providers"]["custom"]["type"] = "openai-chat-sse"
    cfg["providers"]["custom"]["base_url"] = "http://127.0.0.1:1/x"
    cfg["providers"]["custom"]["api_key"] = "k"
    eng = LlmEngine(cfg)
    assert eng.provider_name == "custom"


def test_engine_unknown_type_fails_closed():
    cfg = _cfg()
    cfg["providers"]["custom"]["type"] = "no_such_provider"
    with pytest.raises(ValueError, match="无实现"):
        LlmEngine(cfg)


# ---- 人设 profile：按档位裁决（stateless 注入 / server 不注入）----
def _profile_cfg(**over):
    cfg = _cfg()
    cfg["persona"] = {"inject": "auto", "profile": "doubao-local"}
    cfg.update(over)
    return cfg


def test_stateless_lane_injects_profile_system_message():
    """ark 等 stateless 档：必须产出 system 消息，且正文来自 profile 文件。"""
    eng = LlmEngine(_profile_cfg())
    assert eng.state == "stateless"
    msgs = eng.build_messages([{"role": "user", "content": "在吗"}])
    assert msgs[0]["role"] == "system"
    assert msgs[0]["content"] == (PROFILE_DIR / "doubao-local.md").read_text(
        encoding="utf-8").strip()


def test_server_lane_never_sends_system_message():
    """server 档（gateway）：build_messages 不得出现任何 system 消息。"""
    cfg = _profile_cfg()
    cfg["providers"]["custom"]["state"] = "server"
    eng = LlmEngine(cfg)
    assert eng.state == "server"
    msgs = eng.build_messages([{"role": "user", "content": "在吗"}])
    assert [m["role"] for m in msgs] == ["user"]


def test_missing_profile_file_fails_loudly():
    """profile 文件缺失必须抛错，不许静默返回空串。"""
    cfg = _profile_cfg()
    cfg["persona"]["profile"] = "no-such-profile"
    with pytest.raises(ValueError, match="文件不存在"):
        LlmEngine(cfg).persona()


# ---- openai_responses provider（服务端持上下文）----
from llm.providers.openai_responses import OpenAIResponsesProvider


async def test_responses_streams_output_text_delta():
    captured = {}

    async def handler(request):
        captured["body"] = await request.json()
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await resp.prepare(request)
        for delta in ("你", "好"):
            obj = {"type": "response.output_text.delta", "delta": delta}
            await resp.write(f"data: {json.dumps(obj)}\n\n".encode())
        await resp.write(b"data: [DONE]\n\n")
        await resp.write_eof()
        return resp

    app = web.Application()
    app.router.add_post("/v1/responses", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    prov = OpenAIResponsesProvider({
        "base_url": f"http://127.0.0.1:{port}/v1/responses",
        "api_key": "k", "model": "gateway-agent",
    })
    out = [p async for p in prov.stream_responses("你好", "conv-1")]
    await prov.close()
    await runner.cleanup()

    assert "".join(out) == "你好"
    assert captured["body"]["input"] == "你好"
    assert captured["body"]["conversation"] == "conv-1"
    assert captured["body"]["stream"] is True


async def test_responses_omits_conversation_when_none():
    captured = {}

    async def handler(request):
        captured["body"] = await request.json()
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await resp.prepare(request)
        await resp.write(b"data: [DONE]\n\n")
        await resp.write_eof()
        return resp

    app = web.Application()
    app.router.add_post("/v1/responses", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    prov = OpenAIResponsesProvider({
        "base_url": f"http://127.0.0.1:{port}/v1/responses",
        "api_key": "k", "model": "gateway-agent",
    })
    _ = [p async for p in prov.stream_responses("你好", None)]
    await prov.close()
    await runner.cleanup()
    assert "conversation" not in captured["body"]


async def test_responses_passes_instructions_when_configured():
    captured = {}

    async def handler(request):
        captured["body"] = await request.json()
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await resp.prepare(request)
        await resp.write(b"data: [DONE]\n\n")
        await resp.write_eof()
        return resp

    app = web.Application()
    app.router.add_post("/v1/responses", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    prov = OpenAIResponsesProvider({
        "base_url": f"http://127.0.0.1:{port}/v1/responses",
        "api_key": "k", "model": "gateway-agent",
        "instructions": "语音闲聊模式",
    })
    _ = [p async for p in prov.stream_responses("你好", "conv-1")]
    await prov.close()
    await runner.cleanup()
    assert captured["body"]["instructions"] == "语音闲聊模式"


# ---- provider 能力位：state / tools ----
def test_state_defaults_to_stateless():
    eng = LlmEngine(_cfg())
    assert eng.state == "stateless"
    assert eng.tools is False


def test_state_from_api_responses():
    cfg = _cfg()
    cfg["providers"]["custom"] = {"type": "fake", "api": "responses"}
    eng = LlmEngine(cfg)
    assert eng.state == "server"


def test_state_explicit_overrides_api():
    cfg = _cfg()
    cfg["providers"]["custom"] = {"type": "fake", "api": "responses", "state": "stateless"}
    eng = LlmEngine(cfg)
    assert eng.state == "stateless"


def test_tools_flag_from_provider_class():
    cfg = _cfg()
    cfg["providers"]["custom"] = {"type": "openai_responses",
                                  "base_url": "http://127.0.0.1:1/x", "api_key": "k"}
    eng = LlmEngine(cfg)
    assert eng.state == "server"
    assert eng.tools is True


async def test_responses_sends_utt_header():
    """逐句 ID 以 `X-Utt-Id` 请求头透传；未给 utt 时不发该头（缺省行为零变化）。"""
    captured = {}

    async def handler(request):
        captured["utt"] = request.headers.get("X-Utt-Id")
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await resp.prepare(request)
        await resp.write(b"data: [DONE]\n\n")
        await resp.write_eof()
        return resp

    app = web.Application()
    app.router.add_post("/v1/responses", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    prov = OpenAIResponsesProvider({
        "base_url": f"http://127.0.0.1:{port}/v1/responses",
        "api_key": "k", "model": "m",
    })
    _ = [p async for p in prov.stream_responses("你好", "conv-1", utt="web:abc-u7")]
    assert captured["utt"] == "web:abc-u7"
    _ = [p async for p in prov.stream_responses("你好", "conv-1")]
    assert captured["utt"] is None
    await prov.close()
    await runner.cleanup()


async def test_chat_provider_sends_utt_header():
    """chat 档同样透传逐句 ID（不只在 responses/Gateway 生效）。"""
    captured = {}

    async def handler(request):
        captured["utt"] = request.headers.get("X-Utt-Id")
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await resp.prepare(request)
        await resp.write(b"data: [DONE]\n\n")
        await resp.write_eof()
        return resp

    runner, url = await _serve(handler)
    try:
        prov = OpenAISSEProvider({"base_url": url, "api_key": "k", "model": "m",
                                  "timeout_s": 5})
        _ = [p async for p in prov.stream([{"role": "user", "content": "hi"}],
                                          utt="web:abc-u8")]
        assert captured["utt"] == "web:abc-u8"
        await prov.close()
    finally:
        await runner.cleanup()


async def test_stream_turn_forwards_utt_to_provider():
    """引擎把逐句 ID 交给 provider（server 档与 stateless 档两条路径都要带）。"""
    class ServerP:
        STATE = "server"
        TOOLS = True
        model = "m"
        def __init__(self): self.got = None
        async def stream_responses(self, text, conv, utt=None):
            self.got = utt
            yield "ok"

    class StatelessP:
        STATE = "stateless"
        TOOLS = False
        model = "m"
        def __init__(self): self.got = None
        async def stream(self, messages, **kw):
            self.got = kw.get("utt")
            yield "ok"

    eng = _engine_with(ServerP(), "server")
    _ = [p async for p in eng.stream_turn("在吗", [], "conv-1", utt="web:abc-u9")]
    assert eng.provider.got == "web:abc-u9"

    eng2 = _engine_with(StatelessP(), "stateless")
    _ = [p async for p in eng2.stream_turn("在吗", [], "conv-1", utt="web:abc-u10")]
    assert eng2.provider.got == "web:abc-u10"


async def test_responses_non_200_raises_llm_error():
    async def handler(request):
        return web.json_response({"error": "chain not found"}, status=404)
    app = web.Application()
    app.router.add_post("/v1/responses", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    prov = OpenAIResponsesProvider({
        "base_url": f"http://127.0.0.1:{port}/v1/responses",
        "api_key": "k", "model": "m",
    })
    with pytest.raises(LlmError, match="404"):
        _ = [p async for p in prov.stream_responses("hi", "conv-1")]
    await prov.close()
    await runner.cleanup()


# ---- persona auto：按 provider STATE 裁决 ----
def test_persona_auto_follows_state():
    cfg = _cfg()
    cfg["persona"]["inject"] = "auto"
    cfg["providers"]["custom"] = {"type": "fake", "api": "chat"}
    eng = LlmEngine(cfg)
    assert eng.persona() == "你是知秋"


def test_persona_auto_skips_when_server_state():
    cfg = _cfg()
    cfg["persona"]["inject"] = "auto"
    cfg["providers"]["custom"] = {"type": "fake", "api": "responses"}
    eng = LlmEngine(cfg)
    assert eng.persona() == ""


def test_persona_explicit_server_still_wins():
    cfg = _cfg()
    cfg["persona"]["inject"] = "server"
    eng = LlmEngine(cfg)
    assert eng.persona() == ""


# ---- stream_turn：按 STATE 分叉 + 链失效 fail-open ----
async def test_stream_turn_stateless_uses_messages():
    class P:
        STATE = "stateless"
        TOOLS = False
        model = "m"
        def __init__(self): self.got = None
        async def stream(self, messages, **kw):
            self.got = messages
            yield "ok"
    cfg = _cfg()
    eng = LlmEngine.__new__(LlmEngine)
    eng.cfg = cfg
    eng.provider = P()
    eng.provider_name = "custom"
    eng.model = "m"
    eng.history_turns = 20
    eng.state = "stateless"
    eng.tools = False
    out = [p async for p in eng.stream_turn("在吗", [{"role": "user", "content": "在吗"}], "conv-1")]
    assert "".join(out) == "ok"
    assert eng.provider.got[-1]["content"] == "在吗"

async def test_stream_turn_server_uses_conversation():
    class P:
        STATE = "server"
        TOOLS = True
        model = "m"
        def __init__(self): self.args = None
        async def stream_responses(self, text, conv, utt=None):
            self.args = (text, conv)
            yield "ok"
    cfg = _cfg()
    eng = LlmEngine.__new__(LlmEngine)
    eng.cfg = cfg
    eng.provider = P()
    eng.provider_name = "custom"
    eng.model = "m"
    eng.history_turns = 20
    eng.state = "server"
    eng.tools = True
    out = [p async for p in eng.stream_turn("在吗", [{"role": "user", "content": "在吗"}], "conv-1")]
    assert "".join(out) == "ok"
    assert eng.provider.args == ("在吗", "conv-1")

async def test_stream_turn_failopen_on_chain_invalid():
    class P:
        STATE = "server"
        TOOLS = True
        model = "m"
        def __init__(self): self.calls = []
        async def stream_responses(self, text, conv, utt=None):
            self.calls.append((text, conv))
            if conv is not None:
                raise LlmError("LLM 上游 404: chain not found")
            yield "ok"
    cfg = _cfg()
    eng = LlmEngine.__new__(LlmEngine)
    eng.cfg = cfg
    eng.provider = P()
    eng.provider_name = "custom"
    eng.model = "m"
    eng.history_turns = 20
    eng.state = "server"
    eng.tools = True
    hist = [{"role": "user", "content": "旧话"}]
    out = [p async for p in eng.stream_turn("新话", hist, "conv-1")]
    assert "".join(out) == "ok"
    assert eng.provider.calls[0] == ("新话", "conv-1")
    assert eng.provider.calls[1][1] is None
    assert eng.provider.calls[1][0] == hist


# ---- 补充覆盖：fail-open 边界 / 无 streamer / 换会话 / 厂商差异 / 配置形态 ----
def _engine_with(provider, state: str = "stateless"):
    eng = LlmEngine.__new__(LlmEngine)
    eng.cfg = _cfg()
    eng.provider = provider
    eng.provider_name = "custom"
    eng.model = "m"
    eng.history_turns = 20
    eng.state = state
    eng.tools = bool(getattr(provider, "TOOLS", False))
    return eng


async def test_stream_turn_reraises_non_chain_error():
    """500 这类非链失效错误必须外抛，不能被 fail-open 吞掉（否则会静默重复回答）。"""
    class P:
        STATE = "server"
        TOOLS = True
        async def stream_responses(self, text, conv, utt=None):
            raise LlmError("LLM 上游 500: boom")
            yield ""  # pragma: no cover

    eng = _engine_with(P(), "server")
    with pytest.raises(LlmError, match="500"):
        _ = [p async for p in eng.stream_turn("在吗", [], "conv-1")]


async def test_stream_turn_server_without_streamer_falls_back():
    """声明了 server 却没实现 stream_responses → 按无状态走，不崩。"""
    class P:
        STATE = "server"
        TOOLS = False
        def __init__(self): self.got = None
        async def stream(self, messages, **kw):
            self.got = messages
            yield "ok"

    eng = _engine_with(P(), "server")
    out = [p async for p in eng.stream_turn("在吗", [{"role": "user", "content": "在吗"}], "conv-1")]
    assert "".join(out) == "ok"
    assert eng.provider.got[-1]["content"] == "在吗"


async def test_stream_turn_conversation_changes_per_session():
    """新建对话换 conversation，服务端不复用旧链。"""
    class P:
        STATE = "server"
        TOOLS = True
        def __init__(self): self.convs = []
        async def stream_responses(self, text, conv, utt=None):
            self.convs.append(conv)
            yield "ok"

    eng = _engine_with(P(), "server")
    _ = [p async for p in eng.stream_turn("第一句", [], "conv-a")]
    _ = [p async for p in eng.stream_turn("第二句", [], "conv-b")]
    assert eng.provider.convs == ["conv-a", "conv-b"]


async def test_responses_ignores_reasoning_and_missing_usage():
    """只取 output_text.delta；reasoning 增量忽略，缺 usage 不报错。"""
    async def handler(request):
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await resp.prepare(request)
        for obj in (
            {"type": "response.reasoning_text.delta", "delta": "（思考）"},
            {"type": "response.output_text.delta", "delta": "你"},
            {"type": "response.output_text.delta", "delta": "好"},
            {"type": "response.completed", "response": {"id": "r1"}},
        ):
            await resp.write(f"data: {json.dumps(obj, ensure_ascii=False)}\n\n".encode())
        await resp.write(b"data: [DONE]\n\n")
        await resp.write_eof()
        return resp

    app = web.Application()
    app.router.add_post("/v1/responses", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    prov = OpenAIResponsesProvider({
        "base_url": f"http://127.0.0.1:{port}/v1/responses",
        "api_key": "k", "model": "m",
    })
    out = [p async for p in prov.stream_responses("hi", "conv-1")]
    await prov.close()
    await runner.cleanup()
    assert "".join(out) == "你好"


def test_repo_config_declares_provider_shapes():
    """config.yaml 是真实装配真源：ark=chat/无状态，openai=chat/无状态。"""
    import pathlib
    import yaml
    root = pathlib.Path(__file__).resolve().parents[2]
    cfg = yaml.safe_load((root / "config.yaml").read_text(encoding="utf-8"))
    prov = cfg["llm"]["providers"]
    assert prov["ark"]["type"] == "openai_chat_sse"
    assert prov["ark"]["api"] == "chat"
    assert prov["openai"]["type"] == "openai_chat_sse"
    assert prov["openai"]["api"] == "chat"


# ---- 超限与链失效必须分开（P0 事故配套） ----

async def test_responses_context_overflow_is_context_overflow_not_chain_invalid():
    """Ark 400「超限」单列为 ContextOverflowError；不能混成链失效去 fail-open 重投。"""
    async def handler(request):
        return web.Response(
            status=400,
            text=json.dumps({
                "error": {"message": "Total tokens of multi-modal content and messages "
                                     "exceed max message tokens"},
            }),
        )

    app = web.Application()
    app.router.add_post("/v1/responses", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    prov = OpenAIResponsesProvider({
        "base_url": f"http://127.0.0.1:{port}/v1/responses",
        "api_key": "k", "model": "m",
    })
    with pytest.raises(ContextOverflowError):
        _ = [p async for p in prov.stream_responses("你好", "conv-1")]
    await prov.close()
    await runner.cleanup()


async def test_context_overflow_is_not_retried_by_fail_open():
    """超限不重试：同一句不能打两遍上游（第二遍只会更大、必然再 400）。"""
    class P:
        STATE = "server"
        TOOLS = True
        model = "m"
        def __init__(self): self.calls = []
        async def stream_responses(self, text, conv, utt=None):
            self.calls.append((text, conv))
            raise ContextOverflowError("LLM 上游 400: exceed max message tokens")
            yield ""  # pragma: no cover

    eng = _engine_with(P(), "server")
    with pytest.raises(ContextOverflowError):
        _ = [p async for p in eng.stream_turn("在吗", [], "conv-1")]
    assert len(eng.provider.calls) == 1


async def test_generic_400_still_fails_open_as_chain_invalid():
    """普通 400（非超限）仍按链失效自愈，行为与改造前一致。"""
    class P:
        STATE = "server"
        TOOLS = True
        model = "m"
        def __init__(self): self.calls = []
        async def stream_responses(self, text, conv, utt=None):
            self.calls.append((text, conv))
            if conv is not None:
                raise LlmError("LLM 上游 400: conversation not found")
            yield "ok"

    eng = _engine_with(P(), "server")
    out = [p async for p in eng.stream_turn("在吗", [], "conv-1")]
    assert "".join(out) == "ok"
    assert eng.provider.calls[1][1] is None


async def test_responses_store_only_when_conversation_present():
    """`store` 不再无条件 true：无 conversation（fail-open 重投）时不许在服务端续链。"""
    captured = []

    async def handler(request):
        captured.append(await request.json())
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await resp.prepare(request)
        await resp.write(b"data: [DONE]\n\n")
        await resp.write_eof()
        return resp

    app = web.Application()
    app.router.add_post("/v1/responses", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    prov = OpenAIResponsesProvider({
        "base_url": f"http://127.0.0.1:{port}/v1/responses",
        "api_key": "k", "model": "m",
    })
    _ = [p async for p in prov.stream_responses("你好", "conv-1")]
    _ = [p async for p in prov.stream_responses([{"role": "user", "content": "旧话"}], None)]
    await prov.close()
    await runner.cleanup()

    assert captured[0]["store"] is True      # 有链：服务端持上下文（行为不变）
    assert captured[1]["store"] is False     # 无链：不许顺手落新链（原注释：不许在服务端续链）
    assert "conversation" not in captured[1]


# ---- 当轮用户情绪提示（轻量语气参考，不落历史）----
from llm.core.emotion_note import build as build_emotion_note


def test_emotion_note_keeps_native_label_and_score():
    note = build_emotion_note("happy", 0.682)
    assert "happy" in note and "0.68" in note
    assert "人格" in note and "语气" in note      # 就近原则：只调回应方式，不越人格


def test_emotion_note_skips_missing_and_neutral():
    assert build_emotion_note(None) is None
    assert build_emotion_note("") is None
    assert build_emotion_note("neutral", 0.99) is None
    assert build_emotion_note("NEUTRAL") is None


def test_emotion_note_omits_score_when_missing():
    note = build_emotion_note("sad")
    assert note and "sad" in note and "置信度" not in note
    assert "置信度" not in build_emotion_note("sad", None)


def test_stateless_turn_note_goes_into_system_not_history():
    """stateless 档：提示只拼进本次 system 消息，history 原样不动。"""
    eng = create({"provider": "fake", "history_turns": 20,
                  "persona": {"inject": "client", "system_prompt": "你是知秋。"},
                  "providers": {"fake": {"reply": "收到。"}}})
    hist = [{"role": "user", "content": "在吗"}]
    msgs = eng.build_messages(hist, "（当轮用户语音情绪：happy）")
    assert msgs[0]["role"] == "system"
    assert msgs[0]["content"].startswith("你是知秋。")
    assert "当轮用户语音情绪" in msgs[0]["content"]
    assert hist == [{"role": "user", "content": "在吗"}]     # 长期历史零污染
    assert all("当轮用户语音情绪" not in m["content"] for m in msgs[1:])


async def test_stream_turn_forwards_turn_note_to_stateless_provider():
    class P:
        STATE = "stateless"
        TOOLS = False
        model = "m"
        def __init__(self): self.got = None
        async def stream(self, messages, **kw):
            self.got = messages
            yield "ok"

    eng = _engine_with(P(), "stateless")
    out = [p async for p in eng.stream_turn("在吗", [{"role": "user", "content": "在吗"}],
                                            "conv-1", turn_note="（当轮用户语音情绪：sad）")]
    assert "".join(out) == "ok"
    assert "当轮用户语音情绪" in eng.provider.got[0]["content"]


async def test_stream_turn_turn_note_via_instructions_on_server():
    """server 档：提示走请求级 instructions，不塞进本轮用户输入。"""
    class P:
        STATE = "server"
        TOOLS = True
        model = "m"
        def __init__(self): self.args = None
        async def stream_responses(self, text, conv, utt=None, turn_note=None):
            self.args = (text, conv, turn_note)
            yield "ok"

    eng = _engine_with(P(), "server")
    _ = [p async for p in eng.stream_turn("在吗", [], "conv-1",
                                          turn_note="（当轮用户语音情绪：angry）")]
    assert eng.provider.args == ("在吗", "conv-1", "（当轮用户语音情绪：angry）")


async def test_stream_turn_skips_note_for_provider_without_param():
    """老 provider 不认 turn_note → 静默跳过，回复照常（绝不影响本轮）。"""
    class P:
        STATE = "server"
        TOOLS = True
        model = "m"
        def __init__(self): self.calls = []
        async def stream_responses(self, text, conv, utt=None):
            self.calls.append((text, conv))
            yield "ok"

    eng = _engine_with(P(), "server")
    out = [p async for p in eng.stream_turn("在吗", [], "conv-1",
                                            turn_note="（当轮用户语音情绪：sad）")]
    assert "".join(out) == "ok"
    assert eng.provider.calls == [("在吗", "conv-1")]


async def test_responses_instructions_carry_turn_note():
    """provider 把提示拼在请求级 instructions 末尾（配置的说明保留）。"""
    captured = []

    async def handler(request):
        captured.append(await request.json())
        resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
        await resp.prepare(request)
        await resp.write(b"data: [DONE]\n\n")
        await resp.write_eof()
        return resp

    app = web.Application()
    app.router.add_post("/v1/responses", handler)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = site._server.sockets[0].getsockname()[1]
    prov = OpenAIResponsesProvider({
        "base_url": f"http://127.0.0.1:{port}/v1/responses",
        "api_key": "k", "model": "gateway-agent", "instructions": "语音闲聊模式",
    })
    note = build_emotion_note("surprise", 0.81)
    _ = [p async for p in prov.stream_responses("你好", "conv-1", turn_note=note)]
    _ = [p async for p in prov.stream_responses("你好", "conv-1")]
    await prov.close()
    await runner.cleanup()

    assert captured[0]["instructions"].startswith("语音闲聊模式")
    assert note in captured[0]["instructions"]          # 当轮提示在请求级说明里
    assert captured[0]["input"] == "你好"                # 用户输入保持原样
    assert captured[1]["instructions"] == "语音闲聊模式"  # 无提示时行为不变
