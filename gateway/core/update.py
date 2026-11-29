"""APK 更新清单与下载（临时方案：服务端直接读 `android/dist/`）。

手机只连内网服务，凭据（GitHub token）只留在服务器上，App 不带任何密钥。
链路：Mac 出包 → push → WSL `git pull` → 本模块扫 dist 目录 → 手机点「检查更新」下载。

- `GET /api/update?versionCode=N`：扫 dist 下 `voice-app-{版本}[-release]-vc{code}.apk`，
  取最大 versionCode 与客户端比对（同号优先 release），返回清单（sha256 / size / 下载路径）。
- `GET /download/{name}`：只允许 dist 目录内的 `.apk`，流式返回。

两个端点都复用 `auth.check_auth`（非回环绑定必须带 token，与 WS 口径一致）。
"""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

from aiohttp import web

from . import auth
from common import env

# 文件名约定由 android/build.sh 固定：voice-app-1.4.8-vc24.apk         （debug）
#                                     voice-app-1.4.8-release-vc24.apk （release）
_APK_RE = re.compile(
    r"voice-app-(?P<name>.+?)-(?:(?P<kind>release)-)?vc(?P<code>\d+)\.apk$"
)


def _apk_dir(cfg: dict) -> Path:
    """APK 目录：默认仓库内 `android/dist`，可用 `gateway.apk_dir` 覆盖。"""
    raw = (cfg.get("gateway") or {}).get("apk_dir") or "android/dist"
    p = Path(raw).expanduser()
    return p if p.is_absolute() else env.ROOT / p


def _latest(cfg: dict) -> tuple[Path, int, str] | None:
    """取 dist 下 versionCode 最大的那一个包；目录不存在 / 没有包 → None。

    两种包可能同 versionCode（build.sh 默认不改版本号）：此时**优先 release**。
    debug 包只用于本地调试，被当成更新包发给已装 release 的设备会因证书不同装不上
    （INSTALL_FAILED_UPDATE_INCOMPATIBLE）。
    """
    d = _apk_dir(cfg)
    if not d.is_dir():
        return None
    best: tuple[int, int, Path, str] | None = None
    for f in sorted(d.glob("*.apk")):
        m = _APK_RE.match(f.name)
        if not m:
            continue
        cand = (int(m.group("code")), 1 if m.group("kind") else 0, f, m.group("name"))
        if best is None or cand[:2] > best[:2]:
            best = cand
    return None if best is None else (best[2], best[0], best[3])


def _digest(f: Path) -> tuple[int, str]:
    """大小 + SHA-256。6MB 级别现算即可，不值得加缓存。"""
    h = hashlib.sha256()
    with f.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return f.stat().st_size, h.hexdigest()


def _unauthorized() -> web.Response:
    return web.json_response({"ok": False, "error": "unauthorized"}, status=401)


async def update_handler(request: web.Request) -> web.Response:
    """清单：永远返回服务端现有最新包，由客户端自己判断 hasUpdate。"""
    if not auth.check_auth(request):
        return _unauthorized()

    try:
        current = int(request.query.get("versionCode") or 0)
    except ValueError:
        current = 0

    latest = _latest(request.app["cfg"])
    if latest is None:
        # **不能报 hasUpdate=false**：那会让客户端以为「已是最新」，把
        # 「dist 还没放包 / 路径配错 / 忘了 git pull」这类服务端异常吞掉。
        # 显式 ok=false + error，客户端据此提示「清单异常」而不是「无更新」。
        return web.json_response({
            "ok": False, "current": current, "hasUpdate": False,
            "error": "服务端 dist 下没有 APK（先出包并 git pull）",
        })

    apk, code, name = latest
    size, sha = _digest(apk)
    return web.json_response({
        "ok": True,
        "current": current,
        "hasUpdate": code > current,
        "versionCode": code,
        "versionName": name,
        "size": size,
        "sha256": sha,
        "apkUrl": f"/download/{apk.name}",
    })


async def download_handler(request: web.Request) -> web.Response:
    """APK 下载：只认 dist 目录内的 `.apk`，防路径穿越。"""
    if not auth.check_auth(request):
        return _unauthorized()

    name = request.match_info.get("name") or ""
    # 只允许纯文件名：拆掉任何目录成分后必须原样相等
    if not name.endswith(".apk") or Path(name).name != name:
        raise web.HTTPNotFound()

    path = _apk_dir(request.app["cfg"]) / name
    if not path.is_file():
        raise web.HTTPNotFound()

    return web.FileResponse(
        path,
        headers={
            "Content-Type": "application/vnd.android.package-archive",
            "Content-Disposition": f'attachment; filename="{name}"',
        },
    )
