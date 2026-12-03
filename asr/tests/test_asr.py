"""asr 域单测（spec §8.1：短音频/去重/state 迁移/fake 契约/未知 provider fail-closed）。
不加载 whisper。"""
import re
import sys

import pytest

from asr.bff import AsrNotReady, create
from asr.core import filters

pytestmark = pytest.mark.asyncio


def make_engine(text="你好主人", **entry_over):
    entry = {"text": text, "min_audio_s": 0.2, "min_chars": 1}
    entry.update(entry_over)
    return create({"provider": "fake", "providers": {"fake": entry}})


def pcm(seconds: float) -> bytes:
    return b"\x01\x00" * int(16000 * seconds)


async def test_normal_chinese_sentence_not_killed():
    eng = make_engine("今天天气怎么样")
    await eng.warmup()
    assert await eng.transcribe(pcm(1.0)) == "今天天气怎么样"


async def test_too_short_audio_returns_empty():
    eng = make_engine("你好")
    await eng.warmup()
    assert await eng.transcribe(pcm(0.1)) == ""   # < 0.2s


async def test_duplicate_of_last_returns_empty():
    eng = make_engine("同一句")
    await eng.warmup()
    first = await eng.transcribe(pcm(1.0))
    assert first == "同一句"
    assert await eng.transcribe(pcm(1.0), last_text=first) == ""   # 会话级复读 → 丢弃


async def test_confidence_gate_double_sided():
    """置信度闸双面：低分幻觉丢弃；正常分放行；不配阈值（关闸）低分也放行。"""
    eng = make_engine("江仙子白镜城", confidence=-1.5, min_avg_logprob=-0.9)
    await eng.warmup()
    assert await eng.transcribe(pcm(1.0)) == ""        # 正面：-1.5 < -0.9 → 幻觉丢弃

    eng2 = make_engine("正常的话", confidence=-0.3, min_avg_logprob=-0.9)
    await eng2.warmup()
    assert await eng2.transcribe(pcm(1.0)) == "正常的话"  # 反面 1：高分放行

    eng3 = make_engine("低分但关闸", confidence=-1.5)      # 不配 min_avg_logprob
    await eng3.warmup()
    assert await eng3.transcribe(pcm(1.0)) == "低分但关闸"  # 反面 2：闸关 → 不拦


def _make_engine_with_bias(bias_cfg):
    """context_bias 是 asr 段顶层键（非 provider entry），单独构造。

    `word_dir` 缺省指一个空临时目录：不读仓库真实词表，断言才可复现。
    """
    import tempfile
    bias = dict(bias_cfg)
    bias.setdefault("word_dir", tempfile.mkdtemp())
    return create({"provider": "fake",
                   "context_bias": bias,
                   "providers": {"fake": {"text": "识别文本", "min_audio_s": 0.2,
                                          "min_chars": 1}}})
HIST = [{"role": "user", "content": "聊聊徐志摩"},
        {"role": "assistant", "content": "他是新月派诗人"},
        {"role": "user", "content": "念一首再别康桥"}]


async def test_context_bias_prompt_double_sided():
    """P1 偏置双面：enabled → 历史拼 prompt 透传 provider；disabled/空史 → None。"""
    eng = _make_engine_with_bias({"enabled": True, "max_msgs": 4, "max_chars": 200})
    await eng.warmup()
    prompt = eng.build_bias_prompt(HIST)
    assert prompt and "徐志摩" in prompt and "再别康桥" in prompt
    assert await eng.transcribe(pcm(1.0), prompt=prompt) == "识别文本"
    assert eng.provider.last_prompt == prompt          # 透传到 provider

    eng_off = _make_engine_with_bias({"enabled": False})
    assert eng_off.build_bias_prompt(HIST) is None     # 反面 1：关闸
    assert eng.build_bias_prompt([]) is None           # 反面 2：空史


def test_context_bias_truncation():
    """截尾：超长历史只带 max_chars 尾部（防挤占 decoder 上下文）。"""
    eng = _make_engine_with_bias({"enabled": True, "max_msgs": 4, "max_chars": 10})
    prompt = eng.build_bias_prompt(HIST)
    assert prompt is not None and len(prompt) <= 10 and prompt.endswith("再别康桥")


def test_corpus_context_hotwords_as_json():
    """火山 corpus.context：专名直传热词，必须是**转义 JSON 字符串**。

    实测（2026-11-16）：纯文本 `Gateway、知秋` → 服务端 internal error；
    `{"hotwords":[{"word":"燧原科技"}]}` → 识别「岁元科技」被纠正为「燧原科技」。
    """
    import json
    eng = _make_engine_with_bias({"enabled": True, "hotwords": ["Gateway", "知秋"],
                                  "context_max_chars": 100})
    assert json.loads(eng.build_corpus_context()) == {
        "hotwords": [{"word": "Gateway"}, {"word": "知秋"}]}
    assert _make_engine_with_bias(
        {"enabled": False, "hotwords": ["Gateway"]}).build_corpus_context() is None
    assert _make_engine_with_bias({"enabled": True}).build_corpus_context() is None


def test_corpus_context_budget_truncates_words_not_json():
    """超预算只丢后面的词，绝不产出半个 JSON（半个 JSON 会让整句识别报错）。"""
    import json
    eng = _make_engine_with_bias({"enabled": True, "hotwords": ["Gateway", "知秋", "call-zhiqiu"],
                                  "context_max_chars": 9})
    assert [w["word"] for w in json.loads(eng.build_corpus_context())["hotwords"]] == ["Gateway"]
    tiny = _make_engine_with_bias({"enabled": True, "hotwords": ["Gateway"],
                                   "context_max_chars": 1})
    assert tiny.build_corpus_context() is None          # 一个词都放不进 → 不发


def test_corpus_context_goes_into_request():
    """落点是 `request.corpus`；None/空串 → 请求体与改造前逐字节一致。"""
    from asr.providers.volc_plan_asr_impl import build_request_payload
    plain = build_request_payload({"api_key": "k"})
    assert "corpus" not in plain and "corpus" not in plain["request"]
    assert build_request_payload({"api_key": "k"}, context="") == plain
    with_ctx = build_request_payload({"api_key": "k"}, context='{"hotwords":[]}')
    assert with_ctx["request"]["corpus"] == {"context": '{"hotwords":[]}'}
    assert "corpus" not in with_ctx


async def test_open_stream_context_only_for_capable_provider():
    """能力位 CONTEXT：声明了才塞 kw；没声明的环按老签名调用，不因多余 kw 失败。"""
    eng = _make_engine_with_bias({"enabled": True, "hotwords": ["Gateway"]})
    await eng.warmup()
    await eng.open_stream(context="Gateway")          # fake 没声明 CONTEXT
    assert not getattr(eng.provider, "last_open_kws", {})

    class _Capable:
        CONTEXT = True
        last_kws: dict = {}

        async def open_stream(self, context=None):
            self.last_kws = {"context": context}
            return "handle"

    eng.provider = _Capable()
    assert await eng.open_stream(context="Gateway") == "handle"
    assert eng.provider.last_kws == {"context": "Gateway"}


async def test_engine_is_stateless_without_last_text():
    """引擎不跨调用记状态：不传 last_text 时，连续两句同文本都放行
    （连说两遍同一句话是合法输入，去重是会话级职责）。"""
    eng = make_engine("同一句")
    await eng.warmup()
    assert await eng.transcribe(pcm(1.0)) == "同一句"
    assert await eng.transcribe(pcm(1.0)) == "同一句"


async def test_state_warming_then_ready():
    eng = make_engine()
    assert eng.state() == "warming"
    with pytest.raises(AsrNotReady):
        await eng.transcribe(pcm(1.0))
    await eng.warmup()
    assert eng.state() == "ready"
    await eng.warmup()  # 幂等
    assert eng.state() == "ready"


async def test_fake_provider_contract():
    eng = make_engine("固定文本")
    await eng.warmup()
    assert eng.provider.name == "fake"
    assert await eng.transcribe(pcm(0.5)) == "固定文本"


def test_unknown_provider_fails_closed():
    with pytest.raises(ValueError, match="nope"):
        create({"provider": "nope", "providers": {"fake": {}}})


def test_disabled_provider_fails_closed():
    with pytest.raises(ValueError, match="未启用"):
        create({"provider": "x", "providers": {"x": {"enabled": False}}})


# ---- 过滤链纯逻辑 ----
def test_min_chars_strips_punct():
    assert filters.min_chars_ok("。，", 1) is False
    assert filters.min_chars_ok("好", 1) is True


def test_former_blocklist_words_no_longer_dropped():
    """黑名单已整条删除：旧套话与正常句一律原样返回（环境音/旁人都可能说出这些词）。"""
    for s in ("谢谢观看", "请不吝点赞 订阅 转发 打赏",
              "字幕由 Amara.org 社区提供", "我在看订阅"):
        out = filters.apply_filters(s, audio_s=1.0, min_audio_s=0.2, min_chars=1,
                                    last_text=None)
        assert out == re.sub(r"\s+", "", s), s


def test_logprob_gate_still_drops_low_confidence():
    """黑名单删除不牵连置信度闸：低分仍丢，高分放行。"""
    low = filters.apply_filters("噪声幻觉句", audio_s=1.0, min_audio_s=0.2, min_chars=1,
                                last_text=None, logprob=-0.80, min_logprob=-0.65)
    assert low == ""
    ok = filters.apply_filters("我在看订阅", audio_s=1.0, min_audio_s=0.2, min_chars=1,
                               last_text=None, logprob=-0.30, min_logprob=-0.65)
    assert ok == "我在看订阅"


def test_apply_filters_whitespace_collapsed():
    out = filters.apply_filters("你 好\n 主人", audio_s=1.0, min_audio_s=0.2,
                                min_chars=1, last_text=None)
    assert out == "你好主人"


def test_filter_text_source_decides_which_gate():
    """来源决定闸门：TYPED 不过复读/空白压缩；ASR 照旧过。

    `source` 必填无缺省 —— 漏写直接 TypeError，新增调用点无法「忘记」自报来源。
    """
    from asr.bff import TextSource
    eng = make_engine("订阅")
    assert eng.filter_text("订阅", source=TextSource.TYPED) == "订阅"      # 打字：原样
    assert eng.filter_text("订阅", source=TextSource.ASR) == "订阅"         # 语音：也不再是黑名单词
    assert eng.filter_text("同一句", source=TextSource.TYPED, last_text="同一句") == "同一句"
    assert eng.filter_text("同一句", source=TextSource.ASR, last_text="同一句") == ""
    # 打字保留词间空白（空白压缩是识别产物的归一化，不是给人打的字用的）
    assert eng.filter_text("hello world", source=TextSource.TYPED) == "hello world"
    with pytest.raises(TypeError):
        eng.filter_text("在吗")                                            # 缺 source → 不许调用


# ---------------------------------------------------------------- B 档：火山 Agent Plan ASR 协议

def test_volc_plan_asr_frame_builders():
    """音频帧头：type=audio-only、末包 flags=0b0010、payload 长度大端在前。"""
    import struct

    from asr.providers import volc_plan_asr_impl as m

    frame = m.build_audio_request(b"\x00\x01", last=True)
    assert frame[0] == (0x01 << 4 | 0x01)
    assert frame[1] == (m.MSG_AUDIO_ONLY << 4 | m.FLAG_LAST)
    assert frame[2] == 0x00
    assert struct.unpack(">I", frame[4:8])[0] == 2
    assert frame[8:] == b"\x00\x01"


def test_volc_plan_asr_config_request_is_gzipped_json():
    import gzip
    import json
    import struct

    from asr.providers import volc_plan_asr_impl as m

    frame = m.build_config_request({"user": {"uid": "u"}, "audio": {"rate": 16000}})
    assert frame[1] >> 4 == m.MSG_FULL_CLIENT and frame[2] == 0x11  # json + gzip
    body = frame[8:8 + struct.unpack(">I", frame[4:8])[0]]  # 4B 头 + 4B 长度 + gzip 体
    assert json.loads(gzip.decompress(body).decode())["user"]["uid"] == "u"


def test_volc_plan_asr_parse_response_frame():
    import gzip
    import json
    import struct

    from asr.providers import volc_plan_asr_impl as m

    payload = gzip.compress(json.dumps({"result": {"text": "你好主人"}}).encode())
    frame = (bytes([0x11, m.MSG_FULL_SERVER << 4 | m.FLAG_LAST, 0x01, 0x00])
             + struct.pack(">I", 1) + struct.pack(">I", len(payload)) + payload)
    msg_type, flags, obj = m.parse_response_frame(frame)
    assert msg_type == m.MSG_FULL_SERVER and flags == m.FLAG_LAST
    assert m.extract_text(obj) == "你好主人"


def test_volc_plan_asr_provider_is_ready_without_model():
    from asr.providers.volc_plan_asr_impl import create as create_volc

    assert create_volc({}).state() == "ready"


# ---------------------------------------------------------------- A 档：可选依赖缺失要可见
def _block_import(monkeypatch, exc: BaseException):
    """让 `import sherpa_onnx` 抛指定异常，其它 import 原样放行。"""
    import builtins

    real_import = builtins.__import__

    def fake(name, *a, **kw):
        if name == "sherpa_onnx":
            raise exc
        return real_import(name, *a, **kw)

    monkeypatch.setattr(builtins, "__import__", fake)


def test_sensevoice_missing_dependency_has_actionable_message(monkeypatch):
    """sherpa-onnx 未安装时不许静默：必须报出「缺什么 + 怎么装 + 会怎样」。"""
    from asr.providers.sensevoice_impl import create as create_sensevoice

    _block_import(monkeypatch, ModuleNotFoundError("No module named 'sherpa_onnx'",
                                                  name="sherpa_onnx"))
    prov = create_sensevoice({"model": "m.onnx", "tokens": "tokens.txt"})
    with pytest.raises(RuntimeError) as ei:
        prov._load()
    msg = str(ei.value)
    assert "未安装 sherpa-onnx" in msg
    assert "pip install" in msg            # 给出可执行动作，不是只说「失败」
    assert "兜底" in msg                    # 说清后果：落回兜底链，不会静默降级
    assert prov.state() != "ready"


def test_sensevoice_dll_load_failure_reports_real_cause(monkeypatch):
    """包在、但原生 DLL 加载不了：不许误报「未安装」，要带出真错误与绑定的 DLL 路径。

    2026-11-30：`C:\\Windows\\System32\\onnxruntime.dll`（系统自带旧版 ORT）被先加载时，
    `_sherpa_onnx.pyd` 绑到它上面，报 `%1 不是有效的 Win32 应用程序`。
    """
    from asr.providers.sensevoice_impl import create as create_sensevoice

    _block_import(monkeypatch, ImportError(
        "DLL load failed while importing _sherpa_onnx: %1 不是有效的 Win32 应用程序"))
    prov = create_sensevoice({"model": "m.onnx", "tokens": "tokens.txt"})
    with pytest.raises(RuntimeError) as ei:
        prov._load()
    msg = str(ei.value)
    assert "已安装但原生库加载失败" in msg
    assert "DLL load failed" in msg
    assert "未安装 sherpa-onnx" not in msg  # 不能把加载失败说成没装
    assert "兜底" in msg


def test_sensevoice_preload_native_contract():
    """preload_native 契约两端都要跑（本仓 skipped_max=0，不许平台 skip）。

    非 Windows：必须 no-op 返回 None。
    Windows：装了 sherpa 就锁自带 onnxruntime.dll；没装则静默 None。
    """
    import importlib.util as u

    from asr.providers import sensevoice_impl as impl

    path = impl.preload_native()
    if sys.platform != "win32":
        assert path is None
        return
    if u.find_spec("sherpa_onnx") is None:
        assert path is None
        return
    assert path and path.lower().endswith("onnxruntime.dll")
    assert "sherpa_onnx" in path.lower()



# ---------------------------------------------------------------- 情绪/音频事件旁路（只透传，不判定）

class _FakeResult:
    """最小识别结果对象：只带真机会给的属性（缺省就没有该属性）。"""

    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)


class _FakeSenseStream:
    def __init__(self, result):
        self.result = result

    def accept_waveform(self, *_a):
        pass


class _FakeSenseRec:
    """假的离线识别器：create_stream 直接给预置结果，不加载任何模型。"""

    def __init__(self, result):
        self._result = result

    def create_stream(self):
        return _FakeSenseStream(self._result)

    def decode_stream(self, _stream):
        pass


def _sense_with_result(result):
    from asr.providers.sensevoice_impl import create as create_sensevoice

    prov = create_sensevoice({"model": "m.onnx", "tokens": "tokens.txt"})
    prov._state = "ready"
    prov._rec = _FakeSenseRec(result)
    return prov


@pytest.mark.parametrize("result, want_text, want_emo, want_event", [
    (_FakeResult(text="今天真开心", emotion="<|HAPPY|>", event="<|Speech|>"),
     "今天真开心", "HAPPY", "Speech"),
    # 静音/无法判定：EMO_UNKNOWN 不等于用户情绪 → 置空
    (_FakeResult(text="嗯", emotion="<|EMO_UNKNOWN|>", event="<|Speech|>"),
     "嗯", None, "Speech"),
    # 老模型/字段缺失：属性不存在 → 一律 None，不炸转写
    (_FakeResult(text="在吗"), "在吗", None, None),
])
def test_sensevoice_meta_extraction(result, want_text, want_emo, want_event):
    """情绪/事件只从识别结果里读；HAPPY 透传、EMO_UNKNOWN/缺属性 → None。"""
    prov = _sense_with_result(result)
    text, logprob, meta = prov.transcribe_meta_sync(b"\x00\x00" * 1600)
    assert text == want_text
    assert logprob is None
    assert meta == {"emotion": want_emo, "event": want_event}


def test_sensevoice_detail_contract_unchanged():
    """既有契约不许变：transcribe_detail_sync 仍返回 (文本, avg_logprob)，无第三项。"""
    prov = _sense_with_result(_FakeResult(text="你好", emotion="<|HAPPY|>"))
    out = prov.transcribe_detail_sync(b"\x00\x00" * 1600)
    assert out == ("你好", None)
    assert prov.transcribe_sync(b"\x00\x00" * 1600) == "你好"


async def test_engine_meta_is_additive_and_defaults_empty():
    """引擎旁路：给了情绪就带回；不给（fake 缺省）就是 None 值，文本/门控不变。"""
    eng = make_engine("在呢", emotion="HAPPY", event="Speech")
    await eng.warmup()
    assert await eng.transcribe(pcm(1.0)) == "在呢"          # 老调用面行为不变
    text, meta = await eng.transcribe_with_meta(pcm(1.0))
    assert text == "在呢" and meta == {"emotion": "HAPPY", "event": "Speech"}

    eng2 = make_engine("在呢")
    await eng2.warmup()
    text2, meta2 = await eng2.transcribe_with_meta(pcm(1.0))
    assert text2 == "在呢" and meta2 == {"emotion": None, "event": None}


def test_volc_raw_dump_is_env_gated_and_one_shot(monkeypatch, capsys):
    """ASR_DEBUG_RAW 默认关；打开后每实例只打一次键名，且不含字幕值。"""
    from asr.providers.volc_plan_asr_impl import create as create_volc

    monkeypatch.delenv("ASR_DEBUG_RAW", raising=False)
    prov = create_volc({})
    prov._dump_raw_once({"result": {"text": "不该被打印"}, "reqid": "r"})
    assert capsys.readouterr().out == ""                   # 默认关：零输出

    monkeypatch.setenv("ASR_DEBUG_RAW", "1")
    prov._dump_raw_once({"result": {"text": "不该被打印", "emotions": []}, "reqid": "r"})
    out = capsys.readouterr().out
    assert "top=" in out and "result=" in out and "emotions" in out
    assert "不该被打印" not in out                          # 只打键名，不打值

    prov._dump_raw_once({"result": {"text": "第二次"}, "reqid": "r2"})
    assert capsys.readouterr().out == ""                   # 一次性：不刷屏


# ---------------------------------------------------------------- 火山情绪：请求体 + 解析

def _volc_server_frame(obj: dict, last: bool = True) -> bytes:
    """构造服务端 full-server 帧（sequence + size 两个 u32 前缀，与真机一致）。"""
    import gzip
    import json
    import struct

    from asr.providers import volc_plan_asr_impl as m

    payload = gzip.compress(json.dumps(obj, ensure_ascii=False).encode("utf-8"))
    flags = m.FLAG_LAST if last else 0
    return (bytes([0x11, m.MSG_FULL_SERVER << 4 | flags, 0x01, 0x00])
            + struct.pack(">I", 1) + struct.pack(">I", len(payload)) + payload)


def _fake_volc_ws(monkeypatch, responses: list, stream: bool = False):
    """假 aiohttp 会话：记录发出的帧，按序回放响应帧，全程不走网络。

    `stream=False` → `ws_connect` 返回异步上下文管理器（整句端点用法）；
    `stream=True` → `ws_connect` 可 await（流式端点用法）。
    """
    from asr.providers import volc_plan_asr_impl as m

    class _Msg:
        type = m.aiohttp.WSMsgType.BINARY
        data = None

    class _Ws:
        def __init__(self):
            self.sent = []
            self.closed = False

        async def send_bytes(self, data):
            self.sent.append(data)

        async def receive(self):
            msg = _Msg()
            if not responses:
                msg.type = m.aiohttp.WSMsgType.CLOSE
            else:
                msg.data = responses.pop(0)
            return msg

        async def close(self):
            self.closed = True

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

    ws = _Ws()

    class _Session:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        def ws_connect(self, endpoint, headers=None):
            if stream:  # 流式：真实代码是 `await session.ws_connect(...)`
                async def _connect():
                    return ws
                return _connect()
            return ws

    monkeypatch.setattr(m.aiohttp, "ClientSession", _Session)
    return ws


def test_volc_both_endpoints_enable_emotion_detection():
    """nostream 与 async 两个端点的请求体都要开情绪；参数名错一个服务端就静默忽略。"""
    from asr.providers.volc_plan_asr_impl import build_request_payload, create as create_volc

    bodies = {
        "nostream": build_request_payload({"api_key": "k"}),
        "async": create_volc({"api_key": "k"})._stream_request(),
    }
    for label, body in bodies.items():
        req = body["request"]
        assert req["enable_emotion_detection"] is True, label
        assert req["show_utterances"] is True, label


def test_volc_nostream_sends_flags_on_wire_and_returns_meta(monkeypatch):
    """nostream 真实入口：实际发出的配置帧含情绪开关；文本不变 + 情绪从同一次响应带回。"""
    import gzip
    import json
    import struct

    from asr.providers import volc_plan_asr_impl as m

    obj = {"result": {"text": "今天真开心",
                      "utterances": [{"definite": True,
                                      "additions": {"emotion": "happy",
                                                    "emotion_score": "0.955"}}]}}
    ws = _fake_volc_ws(monkeypatch, [_volc_server_frame(obj)])
    prov = m.create({"api_key": "k"})

    text, logprob, meta = prov.transcribe_meta_sync(b"\x00\x00" * 3200)

    assert text == "今天真开心"                            # 文本口径不变
    assert logprob is None                                # 火山不给 avg_logprob
    assert meta == {"emotion": "happy", "event": None, "emotion_score": 0.955}

    frame = ws.sent[0]                                    # 第一包 = full client request
    assert frame[1] >> 4 == m.MSG_FULL_CLIENT
    size = struct.unpack(">I", frame[4:8])[0]
    body = json.loads(gzip.decompress(frame[8:8 + size]).decode("utf-8"))
    assert body["request"]["enable_emotion_detection"] is True
    assert body["request"]["show_utterances"] is True


def test_volc_extract_definite_uses_last_utterance():
    """火山语义判停：只认**最后一个分句**的 definite。

    `definite: true` = 服务端认为该分句语义已定稿（未配 end_window_size 时由语义决定），
    所以它是判停的唯一外部信号；本帧没有分句字段时返回 None（不覆盖已攒的值）。
    """
    from asr.providers.volc_plan_asr_impl import extract_definite

    assert extract_definite({"result": {"utterances": [
        {"definite": True, "text": "我想想那个"}]}}) is True
    assert extract_definite({"result": {"utterances": [
        {"definite": False, "text": "我想"}]}}) is False
    # 前一分为定稿、最后一段仍在变 → 还没说完
    assert extract_definite({"result": {"utterances": [
        {"definite": True, "text": "你好，"}, {"definite": False, "text": "我想"}]}}) is False
    # 没有分句字段（未开 show_utterances / 老响应）→ None，不倒退
    assert extract_definite({"result": {"text": "没有分句"}}) is None
    assert extract_definite({}) is None


def test_volc_without_utterances_keeps_meta_empty(monkeypatch):
    """未开 show_utterances / 老响应没有分句 → meta 为 None（拿不到就空）。"""
    from asr.providers import volc_plan_asr_impl as m

    _fake_volc_ws(monkeypatch, [_volc_server_frame({"result": {"text": "在吗"}})])
    text, logprob, meta = m.create({"api_key": "k"}).transcribe_meta_sync(b"\x00\x00" * 3200)
    assert (text, logprob, meta) == ("在吗", None, None)


def test_volc_detail_contract_unchanged(monkeypatch):
    """既有契约不变：transcribe_detail_sync 仍是 (文本, None)，transcribe_sync 仍返回文本。"""
    from asr.providers import volc_plan_asr_impl as m

    _fake_volc_ws(monkeypatch, [_volc_server_frame({"result": {"text": "你好"}}),
                                _volc_server_frame({"result": {"text": "你好"}})])
    prov = m.create({"api_key": "k"})
    assert prov.transcribe_detail_sync(b"\x00\x00" * 3200) == ("你好", None)
    assert prov.transcribe_sync(b"\x00\x00" * 3200) == "你好"


@pytest.mark.parametrize("obj, want", [
    # happy：标签 + emotion_score 一起带回
    ({"result": {"utterances": [
        {"definite": True, "additions": {"emotion": "happy", "emotion_score": "0.955"}}]}},
     ("happy", 0.955)),
    # neutral 不算情绪 → 归一为 None（两路口径一致）
    ({"result": {"utterances": [
        {"definite": True, "additions": {"emotion": "neutral", "emotion_score": "0.99"}}]}},
     (None, None)),
    # additions 整块缺失
    ({"result": {"utterances": [{"definite": True, "text": "嗯"}]}}, (None, None)),
    # 未知标签 / 非字符串
    ({"result": {"utterances": [
        {"definite": True, "additions": {"emotion": "bored"}}]}}, (None, None)),
    ({"result": {"utterances": [
        {"definite": True, "additions": {"emotion": 1}}]}}, (None, None)),
    # 没有 utterances 字段（未开 show_utterances）
    ({"result": {"text": "你好"}}, (None, None)),
    # 只有未定稿分句 → 不采信
    ({"result": {"utterances": [
        {"definite": False, "additions": {"emotion": "happy"}}]}}, (None, None)),
])
def test_volc_extract_emotion(obj, want):
    from asr.providers.volc_plan_asr_impl import extract_emotion

    assert extract_emotion(obj) == want


def test_volc_extract_emotion_takes_last_definite():
    """多分句：取最后一个 definite 的标签（未定稿分句即使排在后面也不采信）。"""
    from asr.providers.volc_plan_asr_impl import extract_emotion

    obj = {"result": {"utterances": [
        {"definite": True, "additions": {"emotion": "happy", "emotion_score": "0.9"}},
        {"definite": False, "additions": {"emotion": "sad", "emotion_score": "0.99"}},
        {"definite": True, "additions": {"emotion": "angry", "emotion_score": "0.8"}},
    ]}}
    assert extract_emotion(obj) == ("angry", 0.8)


# ---------------------------------------------------------------- 火山情绪：流式收尾带 meta

async def test_volc_stream_meta_takes_last_definite_of_last_frame(monkeypatch):
    """流式多帧：后到帧的列表更全 → 用最后一帧的最后一个 definite 分句定情绪；文本不变。"""
    from asr.providers import volc_plan_asr_impl as m

    f1 = _volc_server_frame({"result": {"text": "今天真开心", "utterances": [
        {"definite": True, "additions": {"emotion": "happy", "emotion_score": "0.9"}}]}},
        last=False)
    f2 = _volc_server_frame({"result": {"text": "今天真开心啊", "utterances": [
        {"definite": True, "additions": {"emotion": "happy", "emotion_score": "0.9"}},
        {"definite": True, "additions": {"emotion": "angry", "emotion_score": "0.8"}}]}})
    _fake_volc_ws(monkeypatch, [f1, f2], stream=True)
    prov = m.create({"api_key": "k"})

    s = await prov.open_stream()
    text, meta = await prov.finish_stream_with_meta(s)

    assert text == "今天真开心啊"
    assert meta == {"emotion": "angry", "event": None, "emotion_score": 0.8}


@pytest.mark.parametrize("obj, want", [
    # neutral 不算情绪 → None
    ({"result": {"text": "嗯", "utterances": [
        {"definite": True, "additions": {"emotion": "neutral", "emotion_score": "0.99"}}]}},
     {"emotion": None, "event": None, "emotion_score": None}),
    # 分句在，但 additions 整块缺失
    ({"result": {"text": "嗯", "utterances": [{"definite": True, "text": "嗯"}]}},
     {"emotion": None, "event": None, "emotion_score": None}),
    # 整段没有分句字段（未开 show_utterances / 老响应）→ 拿不到就空
    ({"result": {"text": "嗯"}}, None),
])
async def test_volc_stream_meta_neutral_or_missing(monkeypatch, obj, want):
    from asr.providers import volc_plan_asr_impl as m

    _fake_volc_ws(monkeypatch, [_volc_server_frame(obj)], stream=True)
    prov = m.create({"api_key": "k"})
    text, meta = await prov.finish_stream_with_meta(await prov.open_stream())
    assert text == obj["result"]["text"]
    assert meta == want


async def test_volc_stream_keeps_meta_when_later_frame_has_no_utterances(monkeypatch):
    """后一帧没有 utterances 字段 → 不覆盖已攒的 meta（累积状态，不倒退）。"""
    from asr.providers import volc_plan_asr_impl as m

    f1 = _volc_server_frame({"result": {"text": "开心", "utterances": [
        {"definite": True, "additions": {"emotion": "happy", "emotion_score": "0.9"}}]}},
        last=False)
    f2 = _volc_server_frame({"result": {"text": "开心啊"}})
    _fake_volc_ws(monkeypatch, [f1, f2], stream=True)
    prov = m.create({"api_key": "k"})

    text, meta = await prov.finish_stream_with_meta(await prov.open_stream())

    assert text == "开心啊"
    assert meta == {"emotion": "happy", "event": None, "emotion_score": 0.9}


async def test_engine_finish_stream_with_meta_carries_provider_meta():
    """引擎层加法接口：文本仍走同一道文本闸，meta 原样带出；老接口行为不变。"""
    eng = create({"provider": "fake", "providers": {"fake": {
        "text": "在呢", "streaming": True, "emotion": "HAPPY"}}})
    h = await eng.open_stream()
    await eng.feed_stream(h, b"\x00\x00" * 320)

    text, meta = await eng.finish_stream_with_meta(h)

    assert text == "在呢"
    assert meta == {"emotion": "HAPPY", "event": None}

    h2 = await eng.open_stream()
    assert await eng.finish_stream(h2) == "在呢"


async def test_engine_finish_stream_with_meta_falls_back_for_old_provider():
    """provider 没实现新接口 → 退回老 finish_stream，meta 为 None（调用方无需分支）。"""
    class _OldProvider:
        async def finish_stream(self, handle):
            return "老文本"

    eng = create({"provider": "fake", "providers": {"fake": {"text": "在呢"}}})
    eng.provider = _OldProvider()

    assert await eng.finish_stream_with_meta(object()) == ("老文本", None)
    assert await eng.finish_stream(object()) == "老文本"


# ---------------------------------------------------------------- 启动体检：REQUIRES 声明

async def test_missing_requirements_detects_declared_deps(monkeypatch):
    """体检读 provider 的模块级 REQUIRES：没声明→空；声明了且没装→要报出来。

    （2026-11-11 事故：服务被用没装 sherpa_onnx 的解释器起过，切 SenseVoice 才炸。）
    """
    from asr.core import engine as eng_mod
    from asr.providers import fake as fake_mod

    assert eng_mod.missing_requirements("fake") == []            # 没声明 → 不拦
    monkeypatch.setattr(fake_mod, "REQUIRES", ("definitely_not_installed_xyz",),
                        raising=False)
    assert eng_mod.missing_requirements("fake") == ["definitely_not_installed_xyz"]


async def test_asr_providers_declare_third_party_deps():
    """每档都得把第三方依赖写在模块级 REQUIRES，否则启动体检盖不到它。"""
    from asr.core import engine as eng_mod
    from asr.providers import faster_whisper_impl, sensevoice_impl, volc_plan_asr_impl

    assert sensevoice_impl.REQUIRES == ("sherpa_onnx",)
    assert faster_whisper_impl.REQUIRES == ("faster_whisper",)
    assert volc_plan_asr_impl.REQUIRES == ("aiohttp",)
    assert eng_mod.missing_requirements("no-such-provider") == []  # 缺实现另有装配期 fail-closed
