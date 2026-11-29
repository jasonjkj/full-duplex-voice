"""gateway 域单测（spec §8.1 gateway 行）：

鉴权四面：无凭证拒 4401 / 错 token 拒 / 对 token 经 **Bearer** 放行 / **查询串 token 一律拒**（BRD 口径）、
一次性 ticket（单次使用、Bearer 换票、池满 429、非 ASCII 不炸栈）、
Origin 同源校验、bind 非回环 + 空 token → 启动失败（fail-closed）、health 不泄漏 key、hello 协议校验。
fixture 手写 aiohttp.test_utils.TestServer/TestClient。
"""
import asyncio
import json

import pytest
from aiohttp import WSMsgType
from aiohttp.test_utils import TestClient, TestServer

from gateway.core.app import create_app
from gateway.core.auth import AuthConfigError, ensure_bind_auth

TOKEN = "test-token-7f3a"
SECRET_SENTINEL = "ARK_UNITTEST_SENTINEL_KEY"


def make_cfg(**service_over):
    service = {"name": "doubao-voice-test", "bind": "127.0.0.1", "port": 0,
               "token": TOKEN, "home": "~/.doubao/voice"}
    service.update(service_over)
    return {
        "service": service,
        "gateway": {"static_dir": "app/static", "heartbeat_s": 25,
                    "max_msg_bytes": 4194304, "protocol_version": 1},
        "audio": {"in": {"format": "pcm16", "sample_rate": 16000,
                         "channels": 1, "frame_ms": 20},
                  "out": {"format": "mp3"}},
        "vad": {"provider": "energy",
                "providers": {"energy": {"thr_idle": 0.007,
                                         "thr_barge_guard": 0.010}}},
        "asr": {"provider": "fake", "warmup_on_boot": True,
                "providers": {"fake": {"text": "在呢"}}},
        "llm": {"provider": "fake", "history_turns": 20,
                "persona": {"inject": "client", "system_prompt": "p"},
                "providers": {"fake": {"reply": "你好，主人。",
                                       "api_key": SECRET_SENTINEL}}},
        "tts": {"provider": "fake", "concurrency": 1, "lookahead": 1,
                "sentence": {"delimiters": "。！？!?", "min_chars": 3,
                             "hard_wrap_chars": 26, "comma": "，,"},
                "providers": {"fake": {"type": "fake"}}},
        "session": {"idle_close_minutes": 0},
    }


async def make_client(cfg):
    client = TestClient(TestServer(create_app(cfg)))
    await client.start_server()
    return client


HELLO = {"type": "session.hello", "client": "web", "protocol": 1, "accept_audio": ["mp3"]}
AUTH = {"Authorization": f"Bearer {TOKEN}"}


async def _close_code(ws) -> int:
    msg = await ws.receive()
    assert msg.type == WSMsgType.CLOSE, msg
    return ws.close_code


async def _ticket(client, token: str = TOKEN) -> str:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    resp = await client.post("/api/ws-ticket", headers=headers)
    assert resp.status == 200, await resp.text()
    return (await resp.json())["ticket"]


# ------------------------------------------------------------- 鉴权四面
async def test_ws_no_token_rejected_4401():
    client = await make_client(make_cfg())
    try:
        ws = await client.ws_connect("/ws")
        assert await _close_code(ws) == 4401
    finally:
        await client.close()


async def test_ws_wrong_token_header_rejected_4401():
    client = await make_client(make_cfg())
    try:
        ws = await client.ws_connect("/ws", headers={"Authorization": "Bearer wrong-token"})
        assert await _close_code(ws) == 4401
    finally:
        await client.close()


async def test_ws_query_token_rejected_even_when_correct():
    """P1-1：`?token=` 已封禁 —— 正确 token 放 URL 也拒（否则长期 token 会进日志/历史）。

    这条替换掉了旧用例 `test_ws_right_token_query_ok`：那个测试把违规行为固化成了契约。
    """
    client = await make_client(make_cfg())
    try:
        ws = await client.ws_connect("/ws?token=" + TOKEN)
        assert await _close_code(ws) == 4401
        ws2 = await client.ws_connect("/ws", params={"token": "wrong-token"})
        assert await _close_code(ws2) == 4401
    finally:
        await client.close()


async def test_ws_right_token_bearer_header_ok():
    client = await make_client(make_cfg())
    try:
        ws = await client.ws_connect("/ws", headers=AUTH)
        await ws.send_str(json.dumps(HELLO))
        ready = json.loads((await ws.receive()).data)
        assert ready["type"] == "session.ready" and ready["protocol"] == 1
        assert ready["session_id"]
        assert ready["asr"]["state"] in ("warming", "ready")
        assert ready["llm"] == {"provider": "fake", "model": "fake"}
        assert ready["tts"]["chain"], ready
        assert ready["client"]["frame_ms"] == 20
        assert ready["client"]["barge_in_rms"] == 0.010  # thr_barge_guard
        assert ready["client"]["barge_mode"] == "keyword"  # 打断策略随 config 下发
        # 关键词表随 ready 下发（make_cfg 没配 barge.keywords → 缺省就一张「打断」）
        assert ready["client"]["barge_keywords"] == ["打断"]
        # 三槽菜单：大脑 / 听 / 说 + 打断；旧的「语音档位」概念已删除
        menu = ready["overrides"]["menu"]
        assert set(menu) == {"llm", "asr", "tts", "barge"}, menu
        assert "voice" not in menu
        assert ready["asr"]["provider"] == "fake"      # 听槽生效值随 ready 下发（不含 key）
        await ws.close()
    finally:
        await client.close()


async def test_ws_non_ascii_bearer_rejected_without_crashing():
    """P1-2：`Bearer 中文` 曾让 hmac.compare_digest 抛 TypeError（异常栈刷屏）。"""
    client = await make_client(make_cfg())
    try:
        ws = await client.ws_connect("/ws", headers={"Authorization": "Bearer 中文-token"})
        assert await _close_code(ws) == 4401
        resp = await client.post("/api/ws-ticket",
                                 headers={"Authorization": "Bearer 中文-token"})
        assert resp.status == 401        # 换票端点同样不得 500
    finally:
        await client.close()


async def _barge_in_rms_for(vad_entry: dict) -> float:
    """按给定 energy provider 段启动服务，取 ready 里下发的客户端打断阈值。"""
    cfg = make_cfg()
    cfg["vad"] = {"provider": "energy", "providers": {"energy": vad_entry}}
    client = await make_client(cfg)
    try:
        ws = await client.ws_connect("/ws", headers=AUTH)
        await ws.send_str(json.dumps(HELLO))
        ready = json.loads((await ws.receive()).data)
        return ready["client"]["barge_in_rms"]
    finally:
        await client.close()


async def test_barge_in_rms_partial_only_thr_idle():
    """只配 thr_idle → 取 thr_barge_guard 的兜底，不再借 thr_idle 当打断阈值。"""
    assert await _barge_in_rms_for({"thr_idle": 0.02}) == 0.010


async def test_barge_in_rms_partial_only_thr_barge_guard():
    """只配 thr_barge_guard → 直接用该值。"""
    assert await _barge_in_rms_for({"thr_barge_guard": 0.03}) == 0.030


async def test_ws_right_token_bearer_header_ok():
    client = await make_client(make_cfg())
    try:
        ws = await client.ws_connect(
            "/ws", headers={"Authorization": f"Bearer {TOKEN}"})
        await ws.send_str(json.dumps(HELLO))
        ready = json.loads((await ws.receive()).data)
        assert ready["type"] == "session.ready"
        await ws.close()
    finally:
        await client.close()


async def test_ws_loopback_without_token_still_requires_ticket():
    """P1-2：token 未配置 ≠ 免鉴权 —— 回环也必须持票。

    旧行为（回环空 token 直连可用）等于让本机任意网页都能连上语音服务
    （DNS rebinding / 本机端口扫描），现在改为「照样能换票，但 WS 不带票一律 4401」。
    """
    client = await make_client(make_cfg(token=""))
    try:
        ws = await client.ws_connect("/ws")
        assert await _close_code(ws) == 4401

        ticket = await _ticket(client, token="")     # 无 token 也能换票（本档的口令就是票）
        ws2 = await client.ws_connect("/ws", params={"ticket": ticket})
        await ws2.send_str(json.dumps(HELLO))
        ready = json.loads((await ws2.receive()).data)
        assert ready["type"] == "session.ready"
        await ws2.close()
    finally:
        await client.close()


# ------------------------------------------------------------- P1-2：Origin 同源
async def test_ws_cross_origin_upgrade_rejected_403():
    """Origin 与 Host 不同 host → 403（不给浏览器 CSRF 面留口子）。"""
    client = await make_client(make_cfg())
    try:
        resp = await client.get("/ws", headers={"Origin": "http://evil.example.com"})
        assert resp.status == 403
    finally:
        await client.close()


async def test_ws_same_origin_upgrade_allowed():
    """同 host（端口可不同）→ 放行；无 Origin（安卓/脚本）→ 放行。"""
    client = await make_client(make_cfg())
    try:
        # TestClient 的 Host 头形如 127.0.0.1:<port>；Origin 用同 host 即可
        resp = await client.get("/ws", headers={
            "Origin": f"http://{client.server.host}:{client.server.port}"})
        assert resp.status != 403          # 过了 Origin 闸（非 WS 升级请求本身会被 aiohttp 拒）
    finally:
        await client.close()


async def test_ws_origin_whitelist_wins_over_same_host():
    """配了 allowed_origins → 只认白名单（同 host 但不在名单也拒）。"""
    cfg = make_cfg()
    cfg["gateway"]["allowed_origins"] = ["http://voice.local:8320"]
    client = await make_client(cfg)
    try:
        resp = await client.get("/ws", headers={"Origin": "http://127.0.0.1:8320"})
        assert resp.status == 403
        resp2 = await client.get("/ws", headers={"Origin": "http://voice.local:8320"})
        assert resp2.status != 403
    finally:
        await client.close()


# ------------------------------------------------------------- A1：一次性 ticket
async def test_ws_ticket_flow_and_single_use():
    """Bearer 换票 → 带 ticket 建链成功；同一张票第二次必 4401（单次使用）。"""
    client = await make_client(make_cfg())
    try:
        resp = await client.post("/api/ws-ticket",
                                 headers={"Authorization": f"Bearer {TOKEN}"})
        assert resp.status == 200
        body = await resp.json()
        ticket = body["ticket"]
        assert ticket and body["expires_in"] == 30

        ws = await client.ws_connect("/ws", params={"ticket": ticket})
        await ws.send_str(json.dumps(HELLO))
        ready = json.loads((await ws.receive()).data)
        assert ready["type"] == "session.ready"
        await ws.close()

        ws2 = await client.ws_connect("/ws", params={"ticket": ticket})
        assert await _close_code(ws2) == 4401
    finally:
        await client.close()


async def test_ws_ticket_endpoint_requires_bearer():
    """ticket 端点只认 Bearer：无头 / 用 query token 一律 401（长期 token 不进 URL）。"""
    client = await make_client(make_cfg())
    try:
        assert (await client.post("/api/ws-ticket")).status == 401
        assert (await client.post("/api/ws-ticket", params={"token": TOKEN})).status == 401
    finally:
        await client.close()


async def test_ws_ticket_endpoint_open_when_token_unconfigured():
    """回环且 token 未配置 → 照样签发（这一档的鉴权凭证就是票，不是「免鉴权」）。"""
    client = await make_client(make_cfg(token=""))
    try:
        resp = await client.post("/api/ws-ticket")
        assert resp.status == 200
        assert (await resp.json())["ticket"]
    finally:
        await client.close()


async def test_ws_ticket_pool_full_returns_429():
    """P1-2：票据池硬上限 —— 超限拒绝签发（429），不让刷票把内存吃穿。"""
    cfg = make_cfg()
    cfg["gateway"]["max_tickets"] = 2
    client = await make_client(cfg)
    try:
        assert (await client.post("/api/ws-ticket", headers=AUTH)).status == 200
        assert (await client.post("/api/ws-ticket", headers=AUTH)).status == 200
        resp = await client.post("/api/ws-ticket", headers=AUTH)
        assert resp.status == 429
        assert (await resp.json())["error"] == "too_many_tickets"
    finally:
        await client.close()


# ------------------------------------------------------------- 启动闸
def test_bind_non_loopback_empty_token_refuses_startup():
    with pytest.raises(AuthConfigError):
        ensure_bind_auth("0.0.0.0", "")
    with pytest.raises(AuthConfigError):
        create_app(make_cfg(bind="0.0.0.0", token=""))
    # 反面：非回环但有 token / 回环空 token 均可启动
    ensure_bind_auth("0.0.0.0", TOKEN)
    ensure_bind_auth("127.0.0.1", "")
    create_app(make_cfg(bind="0.0.0.0", token=TOKEN))


# ------------------------------------------------------------- health 不泄漏 key
async def test_health_reports_state_only_never_keys():
    client = await make_client(make_cfg())
    try:
        resp = await client.get("/api/health")
        assert resp.status == 200
        body = await resp.text()
        data = json.loads(body)
        assert data["ok"] is True
        assert data["asr"]["state"] in ("warming", "ready", "failed")
        assert data["llm"]["provider"] == "fake"
        assert data["tts"]["active"] == "fake"
        assert SECRET_SENTINEL not in body and TOKEN not in body
    finally:
        await client.close()


# ------------------------------------------------------------- hello 协议校验
async def test_hello_wrong_protocol_gets_fatal_error():
    client = await make_client(make_cfg())
    try:
        ws = await client.ws_connect("/ws", headers=AUTH)
        await ws.send_str(json.dumps({"type": "session.hello", "protocol": 2}))
        err = json.loads((await ws.receive()).data)
        assert err["type"] == "error" and err["code"] == "protocol"
        assert err["fatal"] is True
        msg = await ws.receive()
        assert msg.type == WSMsgType.CLOSE
    finally:
        await client.close()


# ------------------------------------------------------------- 三槽菜单
def _slot_cfg():
    """大脑/说各多一个可选 provider（fake 只作默认、永远不下发）。

    ASR 按 provider 名找模块（不像 tts/llm 认 `type`），测试里不造新的 asr provider。
    """
    cfg = make_cfg()
    cfg["llm"]["providers"]["fake2"] = {"type": "fake", "reply": "你好"}
    cfg["tts"]["providers"]["fake2"] = {"type": "fake"}
    return cfg


async def test_ready_menu_has_three_slots():
    """菜单只有 大脑/听/读 + 打断；每槽带 default/options/meta，客户端不猜默认。"""
    cfg = _slot_cfg()
    client = await make_client(cfg)
    try:
        ws = await client.ws_connect("/ws", headers=AUTH)
        await ws.send_str(json.dumps(HELLO))
        menu = json.loads((await ws.receive()).data)["overrides"]["menu"]
        empty_meta = {"label": "", "desc": ""}
        assert menu["llm"] == {"default": "fake", "options": ["fake2"],
                               "params": {"fake2": []},
                               "meta": {"fake2": empty_meta}}
        assert menu["asr"] == {"default": "fake", "options": [], "params": {}, "meta": {}}
        assert menu["tts"] == {"default": "fake", "options": ["fake2"],
                               "params": {"fake2": []},
                               "meta": {"fake2": empty_meta}}
        assert menu["barge"] == ["auto", "keyword", "off"]
        assert menu["barge_labels"] == {"auto": "自动（说话就停）", "keyword": "只认关键字",
                                        "off": "关"}
        assert "voice" not in menu
        await ws.close()
    finally:
        await client.close()


async def test_tts_params_declared_per_provider():
    """音色挂在各 tts provider 自己的 params 下；不支持就整块空。

    这是「客户端按 kind 渲染、不认 provider 名」的契约真源：选项顺序 = 服务端下发顺序，
    音色默认 = 第一项（切引擎就取第一项，不记住旧值）；语气永远是内部能力、不进菜单。
    """
    cfg = _slot_cfg()
    cfg["tts"]["providers"]["fake2"]["speakers"] = {
        "kefu": "zh_female_kefunvsheng_uranus_bigtts",
        "vv": "zh_female_vv_uranus_bigtts",
    }
    cfg["tts"]["emotion"] = {
        "enabled": "auto", "base_mood": "tender",
        "maps": {"fake2": {"tender": "温柔", "fierce": "凌厉"}},
    }
    client = await make_client(cfg)
    try:
        ws = await client.ws_connect("/ws", headers=AUTH)
        await ws.send_str(json.dumps(HELLO))
        menu = json.loads((await ws.receive()).data)["overrides"]["menu"]
        specs = {p["key"]: p for p in menu["tts"]["params"]["fake2"]}
        assert specs["speaker"]["kind"] == "enum"
        assert specs["speaker"]["options"] == ["kefu", "vv"]
        assert specs["speaker"]["default"] == "kefu"          # 第一项
        assert "mood" not in specs                            # 语气不给用户选
        assert set(menu["tts"]["params"]) == {"fake2"}   # 只有可选引擎才声明参数
        await ws.close()
    finally:
        await client.close()


async def test_hello_switches_slots_and_echoes_effective_values():
    """hello 选说 → 本连接换引擎；ready 回显生效值，共享 services 不动。"""
    cfg = _slot_cfg()
    client = await make_client(cfg)
    try:
        ws = await client.ws_connect("/ws", headers=AUTH)
        await ws.send_str(json.dumps({"type": "session.hello", "client": "android",
                                      "protocol": 1,
                                      "overrides": {"tts": "fake2"}}))
        ready = json.loads((await ws.receive()).data)
        assert ready["asr"]["provider"] == "fake"        # 没选「听」→ 服务端默认
        assert ready["tts"]["active"] == "fake2"
        assert ready["overrides"]["active"] == {"tts": "fake2"}
        assert client.server.app["services"].asr.provider_name == "fake"
        assert client.server.app["services"].tts.active_name == "fake"
        await ws.close()
    finally:
        await client.close()


async def test_tts_slot_chain_has_only_selected_engine():
    """「说」单引擎：选中哪环链里就只有哪环（失败不跨引擎补声、不烧别的额度）。"""
    cfg = _slot_cfg()
    client = await make_client(cfg)
    try:
        ws = await client.ws_connect("/ws", headers=AUTH)
        await ws.send_str(json.dumps({"type": "session.hello", "protocol": 1,
                                      "overrides": {"tts": "fake2"}}))
        ready = json.loads((await ws.receive()).data)
        assert [r["name"] for r in ready["tts"]["chain"]] == ["fake2"]
        await ws.close()
    finally:
        await client.close()


# ------------------------------------------------------------- 启动预热
async def test_startup_warms_default_asr_only():
    """启动期只预热 config 默认的「听」；别的 provider 由会话按需装配。"""
    client = await make_client(make_cfg())
    try:
        tasks = client.server.app["asr_warmups"]
        assert len(tasks) == 1
        await asyncio.gather(*tasks)
        assert client.server.app["services"].asr.state() == "ready"
    finally:
        await client.close()


async def test_slot_engine_build_failure_does_not_break_server():
    """某槽 provider 装配失败 → 会话回落默认并撤掉回显，服务照常可用。"""
    cfg = _slot_cfg()
    cfg["asr"]["providers"]["broken"] = {"type": "no-such-module"}
    client = await make_client(cfg)
    try:
        app = client.server.app
        await asyncio.gather(*app["asr_warmups"])
        assert app["services"].asr.state() == "ready"
        resp = await client.get("/api/health")
        assert resp.status == 200
    finally:
        await client.close()
