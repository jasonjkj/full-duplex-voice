"""局域网起语音服务 + 起前自检（配套文档：`docs/局域网访问手册.md`）。

解决三个「照文档抄也跑不起来」的坑：

1. **PATH 里的 `python3` 未必装了依赖**。本机第一个 python3 是 WorkBuddy 自带的
   3.13.12（`<你的本机路径>/.workbuddy/binaries/...`），没有 aiohttp，
   照 `python3 -m gateway.bff serve` 抄必然 `ModuleNotFoundError`。
   → 本脚本逐个候选解释器实测 `import aiohttp`，挑真正能跑的那个。
2. **非回环绑定要求 token 非空**（`ensure_bind_auth` fail-closed 启动闸），
   配错了不会提前告诉你是哪错，只会「拒绝启动」四个字。
   → 本脚本先把 `service.token` 解析出来验一遍，指明该改哪个文件。
3. **起了之后不知道该连哪个地址**（尤其 token 写错文件时）。
   → 起服务前把局域网 IP 和三种客户端地址打印清楚。
4. **干净 clone 后网页白屏**：`app/static/*.js` 是构建产物、不入库。
   → 起服务前跑 `scripts/ops/check-web-build.py`，**fail-closed**：产物缺失/过期就不起服务，
     并把修复命令（`cd web && npm ci && npm run build`）打出来；`--build` 则自动先构建。

用法：
    python3 scripts/ops/serve-lan.py              # B 档 0.0.0.0:8320
    python3 scripts/ops/serve-lan.py --a          # A 档 config.yaml profile=a :8321
    python3 scripts/ops/serve-lan.py --build      # 产物缺失/过期时先自动构建
    python3 scripts/ops/serve-lan.py --check      # 只体检，不起服务
    python3 scripts/ops/serve-lan.py --bind 127.0.0.1   # 退回本机（token 可空，但仍须换票）

退出码：0 = 服务正常退出；1 = 自检没过（不会尝试起服务）；2 = 没找到可用解释器。
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

# 候选解释器：按「最可能是装了依赖的那个」排序。
# sys.executable 放最后 —— 跑本脚本的那个 python 恰恰是最可能缺依赖的。
# 不写死开发机绝对路径：Framework Python 通过 PATH 里的 python3.13 解析；
# 其余是 Homebrew/系统级标准安装位，跨机器通用，无法从仓库根推导。
CANDIDATES = [
    os.environ.get("DOUBAO_PYTHON", ""),
    shutil.which("python3.13") or "",
    shutil.which("python3") or "",
    "/opt/homebrew/bin/python3",
    "/usr/local/bin/python3",
    "/usr/bin/python3",
    sys.executable,
]

# 自检用的探针：token 解析必须交给真正能 import gateway 的解释器去做，
# 所以这一段是子进程执行的字符串，不是本文件的 import。
PROBE_TOKEN = (
    "import sys; from pathlib import Path; sys.path.insert(0, {root!r});"
    "from common import env;"
    "env.load_env();"
    "cfg = env.load_config({cfg_arg}, profile={profile});"
    "svc = cfg.get('service') or {{}};"
    "print(repr(svc.get('token') or ''));"
    "print(svc.get('port') or '')"
)


def _hr(title: str) -> None:
    print(f"\n── {title} " + "─" * max(0, 58 - len(title)))


def pick_interpreter() -> str | None:
    """挑一个真能 import 项目依赖的解释器。"""
    seen: set[str] = set()
    for cand in CANDIDATES:
        if not cand:
            continue
        cand = os.path.realpath(cand)
        if cand in seen or not os.path.exists(cand):
            continue
        seen.add(cand)
        try:
            r = subprocess.run(
                [cand, "-c", "import aiohttp"],
                capture_output=True, timeout=20,
            )
        except Exception:
            continue
        if r.returncode == 0:
            return cand
    return None


def probe_token(py: str, config: str | None, profile: str | None = None) -> tuple[str, int | None]:
    """解析 service.token / service.port 的真实值（含 ${ENV} 求值；档位覆盖同样生效）。

    返回 (token, port)；解析失败按 ("", None) 处理，交给后面的启动闸报错——fail-closed 不变。
    """
    cfg_arg = f"Path({ str(ROOT) !r}) / '{config}'" if config else "None"
    code = PROBE_TOKEN.format(root=str(ROOT), cfg_arg=cfg_arg, profile=repr(profile))
    r = subprocess.run(
        [py, "-c", code], capture_output=True, text=True, cwd=str(ROOT), timeout=30,
    )
    if r.returncode != 0:
        print(f"   ⚠ config 解析失败（token 按空处理）：{r.stderr.strip().splitlines()[-1:] or ''}")
        return "", None
    # 探针的 stdout 会混入 env.load_env() 的报账行（形如 "env: .env(59) ..."），
    # 所以只能按「最后一行是端口、倒数第二行是 token」倒着取，不能按行号正着索引。
    lines = [ln for ln in r.stdout.strip().splitlines() if ln.strip()]
    port = None
    if lines and lines[-1].strip().isdigit():
        port = int(lines[-1].strip())
        lines = lines[:-1]
    token = ""
    try:
        if lines:
            token = eval(lines[-1])  # noqa: S307 - 只 eval 探针自己 repr 出来的字符串
    except Exception:
        return "", port
    return token, port


def port_in_use(port: int) -> str | None:
    """端口被谁占了，返回描述；没人占返回 None。"""
    try:
        r = subprocess.run(
            ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN"],
            capture_output=True, text=True, timeout=10,
        )
        lines = [ln for ln in r.stdout.splitlines() if "LISTEN" in ln and "COMMAND" not in ln]
        return lines[0].strip() if lines else None
    except FileNotFoundError:
        return None  # 没有 lsof 就不做这项检查，别拿它当硬门槛


def lan_ips() -> list[str]:
    """本机非回环 IPv4。"""
    ips: list[str] = []
    try:
        for iface in ("en0", "en1", "en2"):
            r = subprocess.run(
                ["ipconfig", "getifaddr", iface],
                capture_output=True, text=True, timeout=5,
            )
            ip = r.stdout.strip()
            if ip and ip not in ips:
                ips.append(ip)
    except FileNotFoundError:
        pass
    return ips


def check_web_build(py: str, build: bool) -> bool:
    """网页产物前置校验（fail-closed）：缺产物/过期 → 不起服务，否则上去就是白屏。"""
    script = ROOT / "scripts" / "ops" / "check-web-build.py"
    cmd = [py, str(script)] + (["--build"] if build else [])
    print(f"   → {' '.join(cmd)}")
    r = subprocess.run(cmd, cwd=str(ROOT))
    if r.returncode == 0:
        return True
    print("   ❌ 网页产物不可用，不起服务（起来也是白屏）")
    print("      修复：cd web && npm ci && npm run build"
          "    或：python3 scripts/ops/serve-lan.py --build")
    return False


def main() -> int:
    ap = argparse.ArgumentParser(description="局域网起语音服务 + 起前自检")
    ap.add_argument("--a", action="store_true", help="A 档（profile a :8321）")
    ap.add_argument("--profile", default=None, help="任意档位名（config.yaml 的 profiles.<name>）")
    ap.add_argument("--config", default=None, help="显式指定 config 路径（优先于 --a/--profile）")
    ap.add_argument("--port", type=int, default=None, help="覆盖端口")
    ap.add_argument("--bind", default="0.0.0.0", help="绑定地址，默认 0.0.0.0（局域网可达）")
    ap.add_argument("--check", action="store_true", help="只体检不起服务")
    ap.add_argument("--build", action="store_true", help="网页产物缺失/过期时先自动构建")
    args = ap.parse_args()

    if args.config:
        config: str | None = args.config
    else:
        config = None
    profile: str | None = args.profile or ("a" if args.a else None)
    # 端口优先级：--port > 配置里 service.port（随档位走）> 8320。
    # 档位端口不再在这里硬编码 —— a / fake 都在 profiles 里声明了 8321，
    # 这里再抄一遍就是第二处真源（改一处忘一处的老毛病）。
    port: int = args.port or 0
    bind = args.bind

    _hr("1/3 挑解释器")
    py = pick_interpreter()
    if not py:
        print("   ❌ 没找到带项目依赖的解释器（所有候选都 import 不了 aiohttp）")
        print("   先装依赖：  <正确的python3> -m pip install -r requirements.txt")
        return 2
    print(f"   ✅ {py}")

    _hr("2/3 验 token（非回环必须非空）")
    token, cfg_port = probe_token(py, config, profile)
    if not port:
        port = cfg_port or 8320
    loopback = bind in ("127.0.0.1", "localhost", "::1")
    if loopback:
        print("   ↩ 回环绑定：token 可空，但 WS 仍须一次性 ticket（客户端会自动换票）")
    elif token:
        print(f"   ✅ 已配置（{token[:3]}…{len(token)} 字符）")
    else:
        print("   ❌ 空。非回环绑定的启动闸会拒绝启动，现在改还来得及：")
        print(f"      往 {ROOT / '.local' / 'gateway.env'}（或仓根 .env）追加一行：")
        print("      DOUBAO_VOICE_TOKEN=你自己的一串口令")
        print("      （env.load_env() 三层：进程环境 > .local/gateway.env > 仓根 .env；"
              ".local 已有同名键时，改仓根 .env 会被静默忽略）")
        return 1

    _hr("3/3 验网页产物（未构建 → 白屏，fail-closed）")
    if not check_web_build(py, args.build):
        return 1

    _hr("环境")
    occupied = port_in_use(port)
    if occupied:
        print(f"   ❌ 端口 {port} 已被占：{occupied}")
        print(f"      换端口 --port {port + 1}，或先停掉上面那个进程")
        return 1
    print(f"   ✅ 端口 {port} 空闲")

    # 回环绑定时不许报局域网地址——那是连不上的，报了只会让人白试。
    ips = [] if loopback else lan_ips()
    if loopback:
        print("   ↩ 回环模式：只有本机可连")
    elif not ips:
        print("   ⚠ 没取到局域网 IP（不在 Wi-Fi 上？手机肯定连不上）")
    else:
        print(f"   ✅ 局域网 IP：{', '.join(ips)}")

    _hr("待连接地址")
    print(f"   bind        : {bind}:{port}")
    print(f"   config      : config.yaml" + (f" (profile {profile})" if profile else " (默认)"))
    if ips:
        print(f"   网页/health : http://{ips[0]}:{port}/")
        print(f"   App 地址    : ws://{ips[0]}:{port}/ws")
    else:
        print(f"   网页/health : http://127.0.0.1:{port}/")
        print(f"   App 地址    : ws://127.0.0.1:{port}/ws   ← 只有本机，手机连不上")
    print(f"   token       : {token or '(回环可空，WS 仍需一次性 ticket)'}")
    print("   " + "─" * 58)

    if args.check:
        print("\n--check 模式：体检完毕，不起服务。")
        return 0

    cmd = [py, "-m", "gateway.bff", "serve", "--host", bind, "--port", str(port)]
    if config:
        cmd += ["--config", config]
    if profile:
        cmd += ["--profile", profile]
    print("\n▶ " + " ".join(cmd) + "\n")
    sys.stdout.flush()
    # execv 换进程：Ctrl-C 直达服务，不留一层多余的父进程。
    os.chdir(str(ROOT))
    os.execv(py, cmd)  # noqa: S606 -  intentional exec
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
