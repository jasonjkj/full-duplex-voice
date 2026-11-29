"""WS 鉴权：一次性 ticket / Bearer token / Origin 同源校验。

三条硬规矩（2026-11-05 安全审查 P1）：
1. **长期 token 只走 Authorization: Bearer，绝不放 URL**。`?token=` 分支已删除：
   查询串会进访问日志、Referer、浏览器历史，等于把口令贴在墙上。
2. **空 token ≠ 免鉴权**。回环地址也不再直接放行，仍须持有一次性 ticket，
   否则本机任意网页都能连上来（DNS rebinding / 本机端口扫描）。
3. **Origin 必须与 Host 同源**（浏览器场景）；无 Origin 的非浏览器客户端放行。
"""

import hmac
import ipaddress
from urllib.parse import urlsplit

from aiohttp import web

LOOPBACK_NAMES = {"localhost", "localhost.localdomain"}


class AuthConfigError(RuntimeError):
    """启动期鉴权配置不合法（fail-closed）。"""


def is_loopback(bind: str) -> bool:
    """无法解析的 bind 一律按非回环处理（fail-closed）。"""
    host = (bind or "").strip().lower()
    if host in LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def ensure_bind_auth(bind: str, token: str | None) -> None:
    """启动闸：非回环 + 空 token → 拒绝启动。"""
    if not is_loopback(bind) and not (token or ""):
        raise AuthConfigError(
            f"service.bind={bind!r} 非回环地址，token 为空 → 拒绝启动（fail-closed）；"
            "请配置 service.token / DOUBAO_VOICE_TOKEN 或绑回回环地址")


def extract_token(request: web.Request) -> str | None:
    """只认 `Authorization: Bearer <token>`；查询串里的 token 一律不认。"""
    header = request.headers.get("Authorization", "")
    prefix = "Bearer "
    if not header.startswith(prefix):
        return None
    token = header[len(prefix):].strip()
    return token or None


def same_secret(got: str, expected: str) -> bool:
    """常数时间比对。

    `hmac.compare_digest` 传 str 时只接受 ASCII，非 ASCII 会抛 TypeError
    （实测 `Bearer 中文` 能刷出异常栈）。统一 encode 成 bytes 后再比对。
    """
    try:
        return hmac.compare_digest(got.encode("utf-8"), expected.encode("utf-8"))
    except (TypeError, AttributeError, UnicodeError):
        return False


def check_auth(request: web.Request) -> bool:
    """WS 升级鉴权：先消费 ticket，再看 Bearer。

    ticket 无效直接判失败（不回落 Bearer），避免「坏 ticket + 好 token」也被放行。
    """
    ticket = request.query.get("ticket")
    if ticket:
        store = request.app.get("ws_tickets")
        return bool(store is not None and store.consume(ticket))

    expected = request.app.get("token") or ""
    if not expected:
        # 回环默认档：没有配置 token 也要 ticket —— 不再等于免鉴权。
        return False

    got = extract_token(request)
    if not got:
        return False
    return same_secret(got, expected)


def origin_allowed(request: web.Request, allowed: list[str] | None = None) -> bool:
    """WS 升级的 Origin 校验。

    - 无 Origin：非浏览器客户端（安卓 App / 脚本），不构成 CSRF 面 → 放行。
    - 有 Origin：必须与请求 Host 同 host（端口不同不拦，同机不同端口也算同源宿主机），
      或命中 `gateway.allowed_origins` 白名单。
    - 配了白名单时，Origin 必须命中白名单（不再退回同 host 判断）。
    """
    origin = request.headers.get("Origin")
    if not origin:
        return True

    if allowed:
        normalized = origin.rstrip("/").lower()
        return any(normalized == a.rstrip("/").lower() for a in allowed)

    try:
        origin_parts = urlsplit(origin)
    except ValueError:
        return False
    if not origin_parts.scheme or not origin_parts.hostname:
        return False

    host_header = request.host or ""
    host_name = host_header.rsplit(":", 1)[0] if ":" in host_header else host_header
    # IPv6 形如 [::1]:8320
    if host_name.startswith("["):
        host_name = host_name.split("]")[0] + "]"
    return origin_parts.hostname.lower() == host_name.lower().strip("[]")
