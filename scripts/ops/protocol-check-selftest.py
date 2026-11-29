#!/usr/bin/env python3
"""protocol-check.py 的变异自测（证明断言在真坏时会红，而不是只证明现在绿）。

用法：python3 scripts/ops/protocol-check-selftest.py
做法：把被扫源码整树复制到临时目录（web/src、protocol/*.kt、session/core、gateway/core），
逐条改副本，再跑副本里的 protocol-check.py。不启动服务、不联网，也不在主工作区留任何改动。

两类用例：
  RED_MUTANTS   —— 必须 exit=1 且报错点名（证明「真坏会红」）
  GREEN_MUTANTS —— 必须仍然 exit=0（证明「等价改写不误报」，宁可误报不可漏报也别乱抓）
"""
from __future__ import annotations

import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
CHECK = ROOT / "scripts" / "ops" / "protocol-check.py"

# protocol-check 会扫到的源码（临时树按同样相对路径摆放）。
# 目录整树复制：检查器已改成 glob 收源码，新增一个 .ts/.kt 必须同样被扫到。
FILES = [
    "docs/protocol/voice-ws-v1.yaml",
    "scripts/ops/protocol-check.py",
    "config.yaml",          # 第 10 条断言（帧长不变量）的真源，缺了检查器会 fail-closed
]
DIRS = [
    "web/src",
    "android/app/src/main/java/com/zhiqiu/voice/protocol",
    "session/core",
    "gateway/core",
]

# (名字, [(文件, 原文, 替换)], [报错里必须出现的片段])
# `原文=None` = 新建文件（内容为 `替换`），用来模拟「新加了一个源文件」。
RED_MUTANTS = [
    (
        "① 变量 payload：session.state -> session.state2",
        [("session/core/session.py", 'payload = {"type": "session.state"',
          'payload = {"type": "session.state2"')],
        ["state2", "session/core/session.py:"],
    ),
    (
        "② 只改发送点：session.reset -> session.reset2",
        [("web/src/voice.ts", 'sendJson({ type: "session.reset" })',
          'sendJson({ type: "session.reset2" })')],
        ["reset2", "web/src/voice.ts:"],
    ),
    (
        "② 发送点改坏 + 删 ResetMsg 声明",
        [("web/src/voice.ts", 'sendJson({ type: "session.reset" })',
          'sendJson({ type: "session.reset2" })'),
         ("web/src/protocol.ts", 'export interface ResetMsg { type: "session.reset" }\n', "")],
        ["reset2", "web/src/voice.ts:", "'session.reset' 在 web 未声明"],
    ),
    (
        "② 反方向：新增契约外消息 mute",
        [("web/src/voice.ts", "// ============ 发送与心跳 ============",
          'function _mut() { if (ws) ws.send(JSON.stringify({ type: "mute" })); }\n\n'
          "// ============ 发送与心跳 ============")],
        ["'mute'", "web/src/voice.ts:"],
    ),
    (
        "③ Kotlin 分支只剩注释：pong",
        [("android/app/src/main/java/com/zhiqiu/voice/protocol/Events.kt",
          '            "pong" -> ServerEvent.Pong(ts = o.optLongOrNull("ts"))',
          '            // 旧实现: "pong" -> ServerEvent.Pong(ts = o.optLongOrNull("ts"))')],
        ["pong", "Events.kt"],
    ),
    # ---------------- D2：上行帧长两端统一入口（2026-11-22） ----------------
    (
        "D2 安卓帧长与 config 不一致",
        [("android/app/src/main/java/com/zhiqiu/voice/protocol/Wire.kt",
          "const val FRAME_SAMPLES = 320", "const val FRAME_SAMPLES = 640")],
        ["上行帧长不一致", "android FRAME_SAMPLES=640"],
    ),
    (
        "D2 网页帧长与 config 不一致",
        [("web/src/voice.ts",
          "const FRAME_SAMPLES = 320;", "const FRAME_SAMPLES = 640;")],
        ["上行帧长不一致", "web FRAME_SAMPLES=640"],
    ),
    (
        "D2 网页帧长常量缺失（改名即红）",
        [("web/src/voice.ts",
          "const FRAME_SAMPLES = 320;", "const FRAME_SIZE_SAMPLES = 320;")],
        ["常量 FRAME_SAMPLES 在 web 缺失"],
    ),
    (
        "D2 只改 config 帧长（两端都没动也必须红）",
        [("config.yaml", "frame_ms: 20", "frame_ms: 40")],
        ["上行帧长不一致", "android FRAME_SAMPLES=320", "web FRAME_SAMPLES=320"],
    ),
    # ---------------- 必修 A：注释剥离不得把字符串里的 // 当注释 ----------------
    (
        "A 字符串里的 // 不得吞掉发送点",
        [("web/src/voice.ts",
          "  return `${proto}://${location.host}/ws?ticket=${encodeURIComponent(ticket)}`;",
          '  const u = "http://x"; sendJson({ type: "mute3" });\n'
          "  return `${proto}://${location.host}/ws?ticket=${encodeURIComponent(ticket)}`;")],
        ["mute3", "web/src/voice.ts:"],
    ),
    (
        "A Python 行内 // 不得吞掉 query 取 token",
        [("gateway/core/auth.py", '    ticket = request.query.get("ticket")',
          '    n = 4 // 2; token = request.query.get("token")')],
        ["query 取 token", "gateway/core/auth.py:"],
    ),
    # ---------------- 必修 B：发送点形态 & 扫描面 ----------------
    (
        "B sendJson 走常量（不是紧跟 {）",
        [("web/src/voice.ts", 'sendJson({ type: "session.reset" });',
          'const PROBE_MSG = { type: "mute_probe" };\n  sendJson(PROBE_MSG);')],
        ["mute_probe", "web/src/voice.ts:"],
    ),
    (
        "B 新增源文件里的契约外事件",
        [("web/src/net2.ts", None,
          'const LEAK = { type: "mute2" };\nexport function leak() { return LEAK; }\n')],
        ["mute2", "web/src/net2.ts:"],
    ),
    (
        "B 新增源文件里的非协议字面量（未登记白名单仍要红）",
        [("web/src/net2.ts", None,
          'const HDR = { type: "application/json" };\nexport function hdr() { return HDR; }\n')],
        ["application/json", "web/src/net2.ts:"],
    ),
    (
        "B Python f-string 拼 type（fail-closed）",
        [("session/core/session.py", '        payload = {"type": "session.state", "v": v}',
          '        payload = {"type": f"session.state", "v": v}')],
        ["检查器不认识", "session/core/session.py:"],
    ),
    (
        "B Python 常量间接但解析不到（fail-closed）",
        [("session/core/session.py", '        payload = {"type": "session.state", "v": v}',
          '        payload = {"type": EVT_PROBE, "v": v}')],
        ["检查器不认识", "session/core/session.py:"],
    ),
    (
        "B Python dict(type=...) 形态",
        [("session/core/session.py", 'await self.send_json({"type": "pong", "ts": msg.get("ts")})',
          'await self.send_json(dict(type="pong2", ts=msg.get("ts")))')],
        ["pong2", "session/core/session.py:"],
    ),
]

# 等价改写：必须保持绿（证明没有把合法写法误报成红）；
# 其中两条专门钉白名单机制：登记了就不红，没登记照样红（见上面 RED 用例）
GREEN_MUTANTS = [
    (
        "B Python 常量间接且解析得到已知事件",
        [("session/core/session.py", '        payload = {"type": "session.state", "v": v}',
          '        EVT_STATE = "session.state"\n        payload = {"type": EVT_STATE, "v": v}')],
    ),
    (
        "B Python 未发送的普通 dict 不参与协议断言",
        [("session/core/session.py", '        payload = {"type": "session.state", "v": v}',
          '        hdr = {"type": "application/json"}\n'
          '        payload = {"type": "session.state", "v": v}')],
    ),
    (
        "B web 非协议字面量登记进契约 lints 白名单后不红",
        [("web/src/net2.ts", None,
          'const HDR = { type: "application/json" };\nexport function hdr() { return HDR; }\n'),
         ("docs/protocol/voice-ws-v1.yaml",
          "    - application/javascript    # Blob 的 MIME（voice.ts 里 AudioWorklet 模块）",
          "    - application/javascript\n    - application/json")],
    ),
]


def _stage(dst: Path) -> None:
    for rel in FILES:
        target = dst / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / rel, target)
    for rel in DIRS:
        target = dst / rel
        target.mkdir(parents=True, exist_ok=True)
        if (ROOT / rel).is_dir():
            shutil.copytree(ROOT / rel, target, dirs_exist_ok=True)
        else:  # 单文件（protocol/*.kt 也被 glob 收）
            shutil.copy2(ROOT / rel, target)


def _run(dst: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(dst / "scripts" / "ops" / "protocol-check.py")],
        cwd=dst, capture_output=True, text=True,
    )


def _fresh_tree(tmp: Path) -> Path:
    """每条变异都从干净副本起跑：避免上一个用例新建的文件残留影响下一个。"""
    dst = tmp / "tree"
    if dst.exists():
        shutil.rmtree(dst)
    dst.mkdir(parents=True)
    _stage(dst)
    return dst


def _apply(dst: Path, edits: list[tuple[str, str | None, str]]) -> None:
    for rel, old, new in edits:
        path = dst / rel
        if old is None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(new, encoding="utf-8")
            continue
        text = path.read_text(encoding="utf-8")
        if old not in text:
            raise SystemExit(f"[selftest] 变异锚点不存在：{rel} :: {old!r}")
        path.write_text(text.replace(old, new, 1), encoding="utf-8")


def _resolve_expect_lines(dst: Path, edits: list[tuple[str, str | None, str]],
                          expects: list[str]) -> list[str]:
    """把 `文件.py:行号` 期望按**变异后的副本**重算行号。

    硬编码行号会随同名文件其它改动漂移（2026-11-05 合入 fix-srv 后 session.py 整体位移，
    本自测由绿转红）。期望仍保留「点名到文件:行」的强度，但行号以变异后副本为准。
    """
    resolved: list[str] = []
    for token in expects:
        m = re.fullmatch(r"(.*\.py):(\d+)", token)
        if not m:
            resolved.append(token)
            continue
        rel = m.group(1)
        text = (dst / rel).read_text(encoding="utf-8") if (dst / rel).exists() else ""
        for edit_rel, _old, new in edits:
            if edit_rel != rel or new is None:
                continue
            marker = new.splitlines()[0].strip()
            if marker and marker in text:
                resolved.append(f"{rel}:{text[:text.index(marker)].count(chr(10)) + 1}")
                break
        else:
            resolved.append(token)
    return resolved


def main() -> int:
    failures: list[str] = []
    rows: list[tuple[str, int, bool, str]] = []
    base_code = 0
    with tempfile.TemporaryDirectory(prefix="protocol-check-selftest-") as tmp:
        base = _run(_fresh_tree(Path(tmp)))
        base_code = base.returncode
        if base_code != 0:
            failures.append(f"基线应绿却红了：{base.stderr.strip()}")

        for name, edits, expects in RED_MUTANTS:
            dst = _fresh_tree(Path(tmp))
            _apply(dst, edits)
            expects = _resolve_expect_lines(dst, edits, expects)
            got = _run(dst)
            # 统一分隔符再比对：检查器在 Windows 上输出 `dir\file.py:行`，
            # 期望片段按仓库路径写 `dir/file.py:行`，不归一会把绿判成红。
            out = got.stderr.strip().replace("\\", "/")
            named = all(token in out for token in expects)
            ok = got.returncode == 1 and named
            if not ok:
                failures.append(f"{name}：exit={got.returncode} 点名={named} 输出={out}")
            rows.append((name, got.returncode, named, out.splitlines()[0] if out else ""))

        green_rows: list[tuple[str, int, str]] = []
        for name, edits in GREEN_MUTANTS:
            dst = _fresh_tree(Path(tmp))
            _apply(dst, edits)
            got = _run(dst)
            out = got.stderr.strip()
            if got.returncode != 0:
                failures.append(f"{name}：等价改写应绿却红 exit={got.returncode} 输出={out}")
            green_rows.append((name, got.returncode, out.splitlines()[0] if out else ""))

    print(f"{'变异':<40}{'exit':<6}{'点名':<6}报错")
    print(f"{'（基线）未变异':<40}{base_code:<6}{'-':<6}ok")
    for name, code, named, line in rows:
        print(f"{name:<40}{code:<6}{'是' if named else '否':<6}{line}")
    for name, code, line in green_rows:
        print(f"{name:<40}{code:<6}{'应绿':<6}{line}")

    if failures:
        for f in failures:
            print(f"[selftest] FAIL: {f}", file=sys.stderr)
        return 1
    print(f"[selftest] ok：基线 1 条 + 必红 {len(RED_MUTANTS)} 条 + 等价改写 {len(GREEN_MUTANTS)} 条全部符合预期")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
