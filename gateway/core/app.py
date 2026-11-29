"""aiohttp 应用装配（spec §2.1）：create_app(cfg) -> aiohttp.Application。

路由：`/ws`（WS 端点）、`/api/ws-ticket`（Bearer 换一次性票）、`/api/health`（只报状态布尔/枚举，永不输出 key）、
静态根 app/static/（`/` → voice.html）。on_startup 起 asr 预热后台任务；on_cleanup 善后。
"""
from __future__ import annotations

import asyncio
from contextlib import suppress
from pathlib import Path

from aiohttp import web

from common import env
from . import wiring
from .auth import ensure_bind_auth, same_secret
from .ticket import TicketLimitError, TicketStore
from .update import download_handler, update_handler
from .ws import ws_handler


def _static_root(cfg: dict) -> Path:
    raw = (cfg.get("gateway") or {}).get("static_dir") or "app/static"
    p = Path(raw).expanduser()
    return p if p.is_absolute() else env.ROOT / p


# voice.html 直接引用的编译产物（产物不入库，见 .gitignore）。
# 新增模块时改 `web/src/` 里被引用的入口即可；完整清单由 `scripts/ops/check-web-build.py`
# 动态推导（tsc --listEmittedFiles），这里只保留「页面加载链」的必需项。
# C8（2026-11-06）：这份兜底清单曾漏掉 link.js / transport.js（`--list` 实际 5 个），
# 产物缺失时会「少报两项」而不自知；现在与 `--list --from-src` 逐项一致，并由
# scripts/hooks/test-gate.sh 的静态用例钉住（改了这里不改脚本、或反之，自测必红）。
_WEB_ARTIFACTS = ("voice.js", "protocol.js", "stream.js", "link.js", "transport.js")


def _warn_missing_web_build(static_root: Path) -> None:
    """产物缺失大声提示（否则页面白屏且无任何线索，复核意见 A2）。

    只提醒、不阻断：部署机可能自带产物；规则真源是 `scripts/ops/check-web-build.py`
    （pre-commit 在 web 改动时强制 build + 校验）。
    """
    missing = [n for n in _web_artifacts() if not (static_root / n).is_file()]
    if missing:
        _log(f"[gateway] 网页产物缺失：{', '.join(missing)} → 页面会白屏；"
             f"修复：cd web && npm ci && npm run build")


def _web_artifacts() -> tuple[str, ...]:
    """页面加载链的产物清单：优先读 build 期清单（tsc --listEmittedFiles 结果），
    否则按 `web/src/*.ts` 推导（部署机可能没有 node_modules，不能强依赖编译）。

    清单由 `scripts/ops/check-web-build.py` 写到 `web/node_modules/.cache/web-artifacts.json`
    （该目录已 gitignore，不污染仓库）。
    """
    import json
    manifest = env.ROOT / "web/node_modules/.cache/web-artifacts.json"
    try:
        names = json.loads(manifest.read_text(encoding="utf-8"))
        picked = tuple(n for n in names if isinstance(n, str) and n.endswith(".js"))
        if picked:
            return picked
    except (OSError, ValueError):
        pass
    src = env.ROOT / "web/src"
    try:
        return tuple(sorted(f"{p.stem}.js" for p in src.glob("*.ts")))
    except OSError:
        return _WEB_ARTIFACTS


async def health_handler(request: web.Request) -> web.Response:
    """spec §2.1：{ok, asr:{state,stream}, llm:{provider}, tts:{chain,stream}}——不含任何 key。

    `stream` 段是框架能力的自描述：会不会流式（能力）+ 这次走不走（裁决）+ 为什么（reason）。
    排查「为什么没走流式」不用翻配置猜。
    """
    svc = request.app["services"]
    return web.json_response({
        "ok": True,
        "asr": svc.asr.capability_status(),
        "llm": {"provider": svc.llm.provider_name, "model": svc.llm.model},
        "tts": svc.tts.chain_status(),
    })


async def ws_ticket_handler(request: web.Request) -> web.Response:
    """A1：Bearer 换一次性 WS ticket（30s、单次使用）。长期 token 不进 URL。

    只认 `Authorization: Bearer`：本端点若也收 `?token=`，等于把长期 token 又放回 URL，
    与 BRD 硬规矩自相矛盾。回环且 token 未配置时不再直接签发 —— WS 端会拒收无票连接，
    所以这里照样发票（票本身就是这一档的鉴权凭证）。
    """
    expected = request.app.get("token") or ""
    if expected:
        got = _bearer(request)
        if not got or not same_secret(got, expected):
            return web.json_response({"error": "unauthorized"}, status=401)
    tickets = request.app["ws_tickets"]
    try:
        ticket = tickets.issue()
    except TicketLimitError as e:
        # 票据池满 = 拒绝签发（429 Too Many Requests），客户端按临时故障退避
        return web.json_response({"error": "too_many_tickets", "detail": str(e)}, status=429)
    return web.json_response({"ticket": ticket, "expires_in": tickets.ttl_s})


def _bearer(request: web.Request) -> str:
    header = request.headers.get("Authorization", "")
    prefix = "Bearer "
    return header[len(prefix):].strip() if header.startswith(prefix) else ""


async def index_handler(request: web.Request) -> web.Response:
    return web.FileResponse(request.app["static_root"] / "voice.html")


from common.runlog import log as _log  # 统一落点：控制台 + .local/logs/voice.log


def _warm_task(asr, label: str) -> asyncio.Task:
    """后台预热一路 asr：失败只记一行日志，绝不冒到会话/服务层。"""

    async def run():
        try:
            await asr.warmup()
            _log(f"[gateway] asr 预热完成 {label} state={asr.state()}")
        except Exception as e:
            _log(f"[gateway] asr 预热失败 {label}: {type(e).__name__}: {e}")

    return asyncio.create_task(run())


async def _on_startup(app: web.Application) -> None:
    """服务先起、模型后台预热（spec §6.1）：HTTP/WS 立即可接，asr.state 报 warming。

    只预热 config 默认的「听」引擎；客户端在 hello 里选了别的 provider 时，
    由会话层按需装配 + `warming` 如实上报（不在启动期把每个模型都拉起来）。
    预热一律后台跑（不阻塞接客），失败只记日志。
    """
    asr_cfg = app["cfg"].get("asr") or {}
    if not asr_cfg.get("warmup_on_boot", False):
        return
    svc = app["services"]
    app["asr_warmups"] = [_warm_task(svc.asr, "default")]

    # 启动即自检每一档「能不能被这个解释器真正加载」：
    # `find_spec` 抓不到 DLL 架构错（2026-11-11/12 重复事故：默认档正常，
    # 用户切档才 asr:failed、说话没人听）。这里只 import 依赖、不加载模型，
    # 失败**不阻塞启动、不换档**，只把根因打到启动日志里。
    from asr.core.engine import import_requirements
    for name, entry in (asr_cfg.get("providers") or {}).items():
        if (entry or {}).get("enabled", True) is False:
            continue
        try:
            failed, reason = import_requirements(str(name))
        except Exception as e:  # provider 模块自身 import 失败
            _log(f"[gateway] ⚠ asr 档 {name} 不可加载："
                 f"{type(e).__name__}: {e}")
            continue
        if failed:
            _log(f"[gateway] ⚠ asr 档 {name} 不可加载：{reason}"
                 f"（切到此档会失败，需修依赖）")
        else:
            _log(f"[gateway] asr 档 {name} 依赖可加载")


async def _on_cleanup(app: web.Application) -> None:
    for task in app.get("asr_warmups") or []:
        if not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await task
    svc = app["services"]
    # 进程退出时统一关闭各引擎持有的 HTTP/WS 会话（含按档位按需建的引擎）。
    engines = [svc.asr, svc.tts, svc.llm]
    engines += list(getattr(svc, "llm_engines", None).values()) if \
        getattr(svc, "llm_engines", None) else []
    engines += list(getattr(svc, "asr_engines", None).values()) if \
        getattr(svc, "asr_engines", None) else []
    engines += list(getattr(svc, "tts_engines", None).values()) if \
        getattr(svc, "tts_engines", None) else []
    seen: set[int] = set()
    for eng in engines:
        if id(eng) in seen:
            continue
        seen.add(id(eng))
        close = getattr(eng, "close", None)
        if close is not None:
            with suppress(Exception):
                await close()


def create_app(cfg: dict, *, bind: str | None = None) -> web.Application:
    service = cfg.get("service") or {}
    token = service.get("token") or ""
    gateway_cfg = cfg.get("gateway") or {}
    ensure_bind_auth(bind or service.get("bind") or "127.0.0.1", token)

    app = web.Application()
    app["cfg"] = cfg
    app["token"] = token
    app["ws_tickets"] = TicketStore(
        float(gateway_cfg.get("ticket_ttl_s", 30)),
        max_tickets=int(gateway_cfg.get("max_tickets", 64)),
    )
    app["allowed_origins"] = list(gateway_cfg.get("allowed_origins") or [])
    app["services"] = wiring.build_services(cfg)
    from session.bff import SessionManager
    app["session_manager"] = SessionManager(app["services"])
    app["static_root"] = _static_root(cfg)
    _warn_missing_web_build(app["static_root"])

    app.router.add_get("/ws", ws_handler)
    app.router.add_post("/api/ws-ticket", ws_ticket_handler)
    app.router.add_get("/api/health", health_handler)
    # APK 更新（临时方案：服务端读 android/dist；必须注册在静态根之前，否则被 "/" 抢走）
    app.router.add_get("/api/update", update_handler)
    app.router.add_get("/download/{name}", download_handler)
    app.router.add_get("/", index_handler)
    app.router.add_static("/", app["static_root"], show_index=False)

    app.on_startup.append(_on_startup)
    app.on_cleanup.append(_on_cleanup)
    return app
