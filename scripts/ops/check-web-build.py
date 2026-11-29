#!/usr/bin/env python3
"""网页编译产物前置校验：`app/static/` 的产物必须存在且不比 `web/src/` 旧。

为什么需要：`app/static/*.js` 是构建产物、**不入库**（`.gitignore` 里忽略），
但 `voice.html` 直接引用它们。干净 clone 后不跑 `npm run build` 就起服务 = 白屏，
且页面上没有任何线索（复核意见 A2 / P1-6）。

产物清单不再手写：权威来源是 `tsc --listEmittedFiles`（编译到临时目录后读取 TSFILE 行），
结果缓存在 `web/node_modules/.cache/web-artifacts.json`（该目录已 gitignore，不污染仓库）。
没有 node_modules 的部署机退回「按 web/src/*.ts 推导」，仍然不是硬编码。

用法：
    python3 scripts/ops/check-web-build.py          # 校验，失败返回 1
    python3 scripts/ops/check-web-build.py --build  # 先 `npm run build` 再校验
    python3 scripts/ops/check-web-build.py --list   # 只打印产物名单（每行一个，供其它脚本复用）
    python3 scripts/ops/check-web-build.py --list --from-src  # 强制按 web/src/*.ts 推导

退出码：0 = 产物齐全且不过期；1 = 缺失/过期/构建失败（输出里带修复命令）。
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATIC_DIR = ROOT / "app" / "static"
WEB_DIR = ROOT / "web"
SRC_DIR = WEB_DIR / "src"
TSCONFIG = WEB_DIR / "tsconfig.json"
CACHE_DIR = WEB_DIR / "node_modules" / ".cache"
MANIFEST = CACHE_DIR / "web-artifacts.json"


def _newest(path: Path) -> float:
    if path.is_file():
        return path.stat().st_mtime
    if path.is_dir():
        return max((p.stat().st_mtime for p in path.rglob("*") if p.is_file()), default=0.0)
    return 0.0


def _stamp() -> float:
    """指纹 = src 最新改动 + tsconfig 改动：任一变了就重新问 tsc。"""
    return _newest(SRC_DIR) + _newest(TSCONFIG)


def _from_tsc() -> list[str] | None:
    """权威清单：编译到临时目录，解析 `tsc --listEmittedFiles` 的 TSFILE 行。"""
    tsc = WEB_DIR / "node_modules" / ".bin" / "tsc"
    if not tsc.is_file():
        return None
    with tempfile.TemporaryDirectory() as tmp:
        r = subprocess.run(
            [str(tsc), "-p", str(TSCONFIG), "--outDir", tmp, "--listEmittedFiles"],
            capture_output=True, text=True,
        )
        if r.returncode != 0:
            return None          # 编译报错交给 --build 分支报，这里退回源码推导
        names = sorted({
            Path(line.split(":", 1)[1].strip()).name
            for line in r.stdout.splitlines() if line.startswith("TSFILE:")
        })
    return names or None


def _from_src() -> list[str]:
    """兜底：每个 `web/src/*.ts` 对应一个同名 `.js`（tsc 的 outDir 平铺到 static 根）。"""
    return sorted(f"{p.stem}.js" for p in SRC_DIR.glob("*.ts"))


def artifacts(force: bool = False) -> tuple[list[str], str]:
    """返回 (产物文件名, 来源)。来源 ∈ tsc / cache / src-scan，写进输出便于排障。"""
    stamp = _stamp()
    if not force and MANIFEST.is_file():
        try:
            data = json.loads(MANIFEST.read_text(encoding="utf-8"))
            if abs(float(data.get("stamp", 0)) - stamp) < 1e-9 and data.get("artifacts"):
                return list(data["artifacts"]), "cache"
        except (OSError, ValueError, TypeError):
            pass
    names = _from_tsc()
    if names is None:
        return _from_src(), "src-scan"
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        MANIFEST.write_text(json.dumps({"stamp": stamp, "artifacts": names}, indent=2),
                            encoding="utf-8")
    except OSError:
        pass
    return names, "tsc"


def newest_source_mtime() -> float:
    """`web/src/` 下最新文件的 mtime；目录不存在返回 0（交给缺失分支报错）。"""
    return _newest(SRC_DIR)


def check(names: list[str]) -> list[str]:
    problems: list[str] = []
    if not names:
        return ["没推导出任何网页产物（web/src 为空？）"]
    for name in names:
        if not (STATIC_DIR / name).is_file():
            problems.append(f"缺少产物 app/static/{name}")
    if problems:
        return problems
    newest = newest_source_mtime()
    for name in names:
        if (STATIC_DIR / name).stat().st_mtime < newest:
            problems.append(f"产物过期 app/static/{name}（早于 web/src 最新改动）")
    return problems


def build() -> None:
    npm = shutil.which("npm")
    if not npm:
        raise SystemExit("✗ 找不到 npm（PATH 里没有）→ 装 Node ≥ 22，或手工执行 cd web && npm run build")
    if not (WEB_DIR / "node_modules").is_dir():
        raise SystemExit("✗ web/node_modules 缺失 → 先 cd web && npm ci")
    print(f"→ 构建网页产物（{npm} run build）", flush=True)
    subprocess.run([npm, "run", "build"], cwd=WEB_DIR, check=True)
    MANIFEST.unlink(missing_ok=True)        # 构建后强制重新问 tsc，别用旧清单


def main() -> int:
    ap = argparse.ArgumentParser(description="校验 app/static 网页产物是否齐全且不过期")
    ap.add_argument("--build", action="store_true", help="先跑 npm run build 再校验")
    ap.add_argument("--list", action="store_true",
                    help="只打印推导出的产物名单（每行一个），不做存在性校验")
    ap.add_argument("--from-src", action="store_true",
                    help="配合 --list：强制按 web/src/*.ts 推导（不看 tsc / 缓存）")
    args = ap.parse_args()

    if args.list:
        names = _from_src() if args.from_src else artifacts()[0]
        for name in names:
            print(name)
        return 0

    if args.build:
        try:
            build()
        except subprocess.CalledProcessError as e:
            print(f"✗ npm run build 失败（exit={e.returncode}）", file=sys.stderr)
            return 1

    names, origin = artifacts(force=args.build)
    problems = check(names)
    if problems:
        print("✗ 网页产物不可用：", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        print("  修复：cd web && npm ci && npm run build"
              "（或 python3 scripts/ops/check-web-build.py --build）", file=sys.stderr)
        return 1
    print(f"✓ 网页产物齐全且不过期（清单来源 {origin}，共 {len(names)} 个：{', '.join(names)}）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
