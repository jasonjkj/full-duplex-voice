"""gateway 域统一入口：CLI `python -m gateway.bff serve [--host --port] | check-config`。

serve = 服务入口（env 引导 → config 装配 → 鉴权启动闸 → aiohttp）；
check-config = 复用 scripts/ops/config-check.py 同等逻辑（指针完整性 + ${ENV} 解析）。
"""
from __future__ import annotations

import argparse
import sys
import time


from common.runlog import log as _log  # 统一落点：控制台 + .local/logs/voice.log


def _cmd_serve(argv: list[str]) -> int:
    from aiohttp import web

    from pathlib import Path

    from common import env, runlog
    from .core.app import create_app
    from .core.auth import AuthConfigError, ensure_bind_auth

    parser = argparse.ArgumentParser(prog="python -m gateway.bff serve")
    parser.add_argument("--host", default=None, help="覆盖 service.bind")
    parser.add_argument("--port", type=int, default=None, help="覆盖 service.port")
    parser.add_argument("--config", default=None, help="覆盖 config.yaml 路径（冒烟/e2e 用）")
    parser.add_argument("--profile", default=None,
                        help="档位覆盖名（config.yaml 的 profiles.<name>；也可用 DOUBAO_PROFILE）")
    args = parser.parse_args(argv)

    # 日志落盘先于 env 引导：`.env` 加载了哪几份、多少变量，也是排障要看的一行。
    # `--config` 只影响业务配置，**日志目录固定**（排障时不用猜路径）；
    # 追加写 + 按大小滚动，进程重启只多一条启动边界，不再覆盖上一轮现场。
    log_path = runlog.setup(env.ROOT / ".local" / "logs")
    env.load_env()
    try:
        cfg = env.load_config(
            Path(args.config).expanduser() if args.config else None,
            profile=args.profile,
        )
    except env.ConfigError as e:
        _log(f"[gateway] config 装配失败: {e}")
        return 1
    service = cfg.get("service") or {}
    host = args.host or service.get("bind") or "127.0.0.1"
    port = args.port or int(service.get("port") or 8320)
    try:
        ensure_bind_auth(host, service.get("token"))
    except AuthConfigError as e:
        _log(f"[gateway] 拒绝启动: {e}")
        return 1
    _log(f"[gateway] serving on http://{host}:{port} （ws: /ws, health: /api/health）")
    _log(f"[gateway] 日志文件 {log_path}（追加写，10MB × 5 滚动）")
    web.run_app(create_app(cfg, bind=host), host=host, port=port)
    return 0


def _cmd_check_config(argv: list[str]) -> int:
    import importlib.util

    from common import env

    env.load_env()
    script = env.ROOT / "scripts" / "ops" / "config-check.py"
    spec = importlib.util.spec_from_file_location("config_check", script)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    old_argv = sys.argv
    sys.argv = [str(script)] + list(argv)  # 可带一个可选 config 路径参数
    try:
        return mod.main()
    finally:
        sys.argv = old_argv


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "serve":
        return _cmd_serve(args[1:])
    if args and args[0] == "check-config":
        return _cmd_check_config(args[1:])
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
