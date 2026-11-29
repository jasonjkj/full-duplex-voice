#!/usr/bin/env python3
"""WS 协议 v1 契约漂移检查：读 docs/protocol/voice-ws-v1.yaml，静态比对两端源码。

用法：python3 scripts/ops/protocol-check.py [契约路径]   退出码 0=通过。
10 条断言（全部是名字/字段/常量的文本比对，< 1 秒，不启动服务、不联网）：
  1. s2c 事件名 + 未知事件丢弃，两端都在（`events_web_only` 只要求 Web 有）
  2. c2s 消息名，两端都在（平台能力声明为 false 的允许缺席）
  3. 关键常量数值，两端一致（只认 `const/val` 行，注释里的数字不算）
  4. hello 字段集：两端出现的字段都必须在契约声明内，required 必须两端都有
  5. 二进制帧头字段齐全，`last` 缺省语义两端一致
  6. platforms 声明为 true 的能力，在对应源码里能找到符号
  7. `auth.forbidden_in_url=true` ⇒ 服务端源码不得出现 query 取 token
  8. 服务端**所有**经 `send_json` / `json.dumps` 出去的 `{"type": …}`（含先赋给变量、
     `dict(type=…)` 的形态）⊆ 契约 s2c.events（反向：服务端不得私自新增事件；报错点名文件:行）。
     常量间接能解析就按常量判；`f"{…}"` 等解析不到的写法一律 fail-closed 报红。
  9. web 源码里**所有**对象字面量的 `type: "<字面量>"` ⊆ 契约 c2s
     （不要求紧跟 `sendJson`：常量间接、新增文件同样要扫到；非协议字面量走契约 `lints` 白名单）
 10. 上行帧长不变量（两端统一入口）：`FRAME_SAMPLES` == `config.yaml audio.in.sample_rate × frame_ms / 1000`
     （320 与 frame_ms: 20 是隐性相等的两个值，改一侧不改另一侧两边都不会红）。

P2 结构性断言（同文件内）：
  - `switch(msg.type)` 的 case 集合与 `KNOWN_EVENT_TYPES` 双向等值
  - `buildHello` 的字段断言看真实赋值（对象字面量键 + `hello.x =`），不看单词存在
"""
from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402

DEFAULT_CONTRACT = ROOT / "docs" / "protocol" / "voice-ws-v1.yaml"
CONFIG_YAML = ROOT / "config.yaml"          # 上行帧长（audio.in.frame_ms / sample_rate）真源
ANDROID_DIR = ROOT / "android/app/src/main/java/com/zhiqiu/voice"
EVENTS_KT = ANDROID_DIR / "protocol" / "Events.kt"
WEB_PROTOCOL_TS = ROOT / "web" / "src" / "protocol.ts"
GATEWAY_DIR = ROOT / "gateway" / "core"
SESSION_DIR = ROOT / "session" / "core"


def _glob_sources(*patterns: str) -> list[Path]:
    """按 glob 收源码，不再写死文件名：新加一个 .ts/.kt 必须同样被扫到。

    旧实现把 `SOURCES` 写死成两个文件，`web/src/net2.ts` 里的契约外事件全量漏扫。
    """
    out: list[Path] = []
    for pat in patterns:
        out.extend(sorted(ROOT.glob(pat)))
    return out


WEB_SOURCES = _glob_sources("web/src/**/*.ts")
ANDROID_PROTOCOL_SOURCES = _glob_sources(
    "android/app/src/main/java/com/zhiqiu/voice/protocol/**/*.kt")

# 平台 → 各断言要扫的文件（web 的协议纯逻辑已抽到 protocol.ts，目录全量拼起来比对）
SOURCES = {
    "android": {
        "events": ANDROID_PROTOCOL_SOURCES, "wire": ANDROID_PROTOCOL_SOURCES,
        "hello": ANDROID_PROTOCOL_SOURCES,
    },
    "web": {
        "events": WEB_SOURCES, "wire": WEB_SOURCES, "hello": WEB_SOURCES,
    },
}

# 能力位 → 源码里必须能找到的符号（缺一个即「声明说支持、代码里没有」）
CAPABILITY_SYMBOLS = {
    "text": ['"input.text"', "fun text("],
    "session_restore": ["session_id", "history"],
    "overrides": ['"overrides"'],
    "flush": ['"input.flush"', "fun flush("],
}


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except OSError as e:
        raise SystemExit(f"[protocol-check] 读不到 {path}: {e}")


def _camel_to_snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()


def _hello_kotlin_fields(text: str) -> set[str]:
    """Kotlin hello(...) 形参 + 函数体内 put 的字段名（驼峰转 snake_case）。"""
    m = re.search(r"fun hello\((.*?)\)\s*:\s*String\s*\{(.*?)\n    \}", text, re.S)
    if not m:
        return set()
    fields = {_camel_to_snake(p) for p in re.findall(r"(\w+)\s*:", m.group(1))}
    # 只收顶层构造：`val o = JSONObject()` 后链式 .put，以及 `o.put(...)`；
    # history 元素里的 .put("role"/"content") 是嵌套结构，不算 hello 字段。
    fields |= set(re.findall(r'\n\s+\.put\(\s*"([^"]+)"', m.group(2)))
    fields |= set(re.findall(r'\bo\.put\(\s*"([^"]+)"', m.group(2)))
    return fields


def _brace_block(text: str, start: int) -> str:
    """从 `start`（指向 `{`）配平大括号，返回整段（含花括号）。"""
    depth = 0
    for idx in range(start, len(text)):
        if text[idx] == "{":
            depth += 1
        elif text[idx] == "}":
            depth -= 1
            if depth == 0:
                return text[start:idx + 1]
    return ""


def _hello_ts_fields(text: str) -> set[str]:
    """P2：看 `buildHello` 的真实赋值，不是「文件里出现过这个词」。

    旧实现只读 `interface HelloMsg` —— 把 `hello.session_id = sid` 删掉仍然全绿。
    新实现：整段函数体（配平大括号）→ 对象字面量的键 + `hello.<field> = ...` 赋值。
    """
    # 返回类型写在参数列表之后：先定位 `): HelloMsg {`，再配平函数体大括号。
    # （直接找 `buildHello(` 之后的第一个 `{` 会命中形参类型字面量 `{ sessionId?: ... }`）
    sig = re.search(r"export function buildHello\(.*?\)\s*:[^{\n]*\{", text, re.S)
    if not sig:
        return set()
    body = _brace_block(text, sig.end() - 1)
    if not body:
        return set()
    literal = re.search(r"const hello[^=]*=\s*\{(.*?)\};", body, re.S)
    fields = set(re.findall(r"(\w+)\s*:", literal.group(1))) if literal else set()
    fields |= set(re.findall(r"hello\.(\w+)\s*=", body))              # 条件赋值
    return fields


def _blank(text: str) -> str:
    """等长空白替换并保留换行：字符偏移与行号不变，报错才能点到真实 file:line。"""
    return re.sub(r"[^\n]", " ", text)


_STRING_QUOTES = ('"', "'", "`")


def _strip_comments(text: str) -> str:
    """剔除注释，但只认「代码态」里的 `//` 与 `/* */`。

    旧实现用正则 `//[^\n]*`，把字符串里的 `://` 当注释起始：
      `const u = "http://x"; sendJson({type:"mute3"});` 整行被抹平（实测 exit=0）；
      `web/src/voice.ts` 的 `wsUrl` 本身含 `://`，发送点写同一行就会踩。
    Python 源码同样被抹（`n = 4 // 2; token = request.query.get("token")` 让断言 7 旁路）。
    这里逐字符扫状态机：字符串 / 模板串 / Kotlin raw string 里的 `//` 一律是内容。
    """
    out: list[str] = []
    i, n = 0, len(text)
    state = "code"
    while i < n:
        c = text[i]
        if state == "code":
            if c in _STRING_QUOTES:
                state = c
                out.append(c)
                i += 1
            elif c == "/" and i + 1 < n and text[i + 1] == "/":
                j = text.find("\n", i)
                j = n if j < 0 else j
                out.append(_blank(text[i:j]))
                i = j
            elif c == "/" and i + 1 < n and text[i + 1] == "*":
                j = text.find("*/", i + 2)
                j = n if j < 0 else j + 2
                out.append(_blank(text[i:j]))
                i = j
            else:
                out.append(c)
                i += 1
        else:                                    # 字符串 / 模板串内部
            if c == "\\" and i + 1 < n:
                out.append(text[i:i + 2])
                i += 2
            elif c == state:
                out.append(c)
                i += 1
                state = "code"
            else:
                out.append(c)
                i += 1
    return "".join(out)


def _rel(path: Path) -> str:
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def _const_value(text: str, name: str) -> float | None:
    """只从 `const/val` 声明行取数值（`const val X = 16000` / `const X = 16000`）。"""
    pattern = (rf"^\s*(?:export\s+)?(?:const\s+)?(?:val\s+)?{re.escape(name)}"
               r"\b[^=\n]*=\s*(-?[\d_.]+)")
    m = re.search(pattern, _strip_comments(text), re.M)
    if not m:
        return None
    return float(m.group(1).replace("_", ""))


def _audio_in_config() -> dict:
    """`config.yaml` 的 `audio.in`（上行帧长真源：`sample_rate` + `frame_ms`）。"""
    try:
        cfg = yaml.safe_load(CONFIG_YAML.read_text(encoding="utf-8"))
    except Exception as e:
        raise SystemExit(f"[protocol-check] 读不到帧长真源 {_rel(CONFIG_YAML)}: {e}")
    return ((cfg or {}).get("audio") or {}).get("in") or {}


def _web_known_types(text: str) -> set[str]:
    """Web 事件闸清单（注释先剥掉：注释里的名字不算代码）。"""
    m = re.search(r"const KNOWN_EVENT_TYPES\s*=\s*new Set\(\[(.*?)\]\);",
                  _strip_comments(text), re.S)
    return set(re.findall(r'"([^"]+)"', m.group(1))) if m else set()


def _web_switch_cases(text: str) -> set[str]:
    """`switch (msg.type)` 的 case 集合（配平大括号取整段，避免命中别处的 case）。"""
    text = _strip_comments(text)
    m = re.search(r"switch\s*\(\s*msg\.type\s*\)\s*\{", text)
    if not m:
        return set()
    start = m.end() - 1
    depth = 0
    for idx in range(start, len(text)):
        if text[idx] == "{":
            depth += 1
        elif text[idx] == "}":
            depth -= 1
            if depth == 0:
                return set(re.findall(r'case\s+"([^"]+)"\s*:', text[start:idx]))
    return set()


def _android_event_branches(text: str) -> set[str]:
    """Kotlin `when (o.optString("type", ""))` 的真实分支（注释已剥）。

    旧实现靠整文件子串匹配：把 `"pong" -> …` 改成注释仍算「有」，检查器照样绿。
    """
    text = _strip_comments(text)
    m = re.search(r'when\s*\(\s*o\.optString\(\s*"type"\s*,\s*""\s*\)\s*\)\s*\{', text)
    if not m:
        return set()
    block = _brace_block(text, m.end() - 1)
    return set(re.findall(r'"([^"]+)"\s*->', block))


def _parse_py(path: Path) -> ast.Module:
    try:
        return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    except SyntaxError as e:
        raise SystemExit(f"[protocol-check] 解析失败 {_rel(path)}: {e}")


# 服务端把 JSON 帧发出去的两种写法：`await self.send_json(...)` 与 `ws.send_str(json.dumps(...))`
_SEND_JSON_FUNCS = ("send_json", "dumps")


def _py_str_consts(tree: ast.AST) -> dict[str, str]:
    """任意层级的 `NAME = "字面量"`（用来解析 `{"type": EVT_X}`）。"""
    out: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            target, value = node.target, node.value
        else:
            continue
        if (isinstance(target, ast.Name) and isinstance(value, ast.Constant)
                and isinstance(value.value, str)):
            out.setdefault(target.id, value.value)
    return out


def _assigned_values(tree: ast.AST, name: str) -> list[ast.AST]:
    """`name = ...` 的所有右值（含注解赋值），用于 `payload = {...}; send_json(payload)`。"""
    values: list[ast.AST] = []
    for node in ast.walk(tree):
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and node.targets[0].id == name):
            values.append(node.value)
        elif (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
              and node.target.id == name and node.value is not None):
            values.append(node.value)
    return values


def _type_bearing(node: ast.AST) -> tuple[ast.expr, int] | None:
    """`{"type": X}` dict 或 `dict(type=X)` 里 type 的值节点与行号；与 type 无关返回 None。"""
    if isinstance(node, ast.Dict):
        for key, value in zip(node.keys, node.values):
            if isinstance(key, ast.Constant) and key.value == "type":
                return value, node.lineno
        return None
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "dict":
        for kw in node.keywords:
            if kw.arg == "type":
                return kw.value, node.lineno
    return None


def _sent_payload_nodes(tree: ast.AST) -> list[ast.AST]:
    """所有经 `send_json` / `json.dumps` 出去的 dict（含先赋给变量、`dict(type=…)` 的形态）。

    只看「真发出去的」：outbound.py 里二进制帧头的 `{"type": kind}` 不是 JSON 事件，
    拿它报红等于噪声。
    """
    out: list[ast.AST] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = (func.attr if isinstance(func, ast.Attribute)
                else func.id if isinstance(func, ast.Name) else "")
        if name not in _SEND_JSON_FUNCS:
            continue
        for arg in node.args:
            out.extend(_assigned_values(tree, arg.id) if isinstance(arg, ast.Name) else [arg])
    return out


def _server_event_types() -> tuple[dict[str, list[str]], list[str]]:
    """服务端下行 JSON 事件：事件名 → [文件:行]；另返回「检查器不认识的写法」。

    覆盖面（旧实现漏掉的形态都在）：走变量的 dict、常量间接 `{"type": EVT_X}`、
    `dict(type="x")`、f-string。前三种能解析就按解析结果判，其余 fail-closed 报红
    （宁可误报不可漏报）。
    """
    found: dict[str, list[str]] = {}
    unknown: list[str] = []
    for d in (SESSION_DIR, GATEWAY_DIR):
        for path in sorted(d.glob("*.py")):
            tree = _parse_py(path)
            consts = _py_str_consts(tree)
            rel = _rel(path)
            for node in _sent_payload_nodes(tree):
                hit = _type_bearing(node)
                if hit is None:
                    continue
                value, line = hit
                name: str | None = None
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    name = value.value
                elif isinstance(value, ast.Name) and value.id in consts:
                    name = consts[value.id]
                if name is None:
                    unknown.append(f"{rel}:{line}（{ast.unparse(value)}）")
                    continue
                found.setdefault(name, []).append(f"{rel}:{line}")
    return found, unknown


def _kotlin_client_types() -> dict[str, str]:
    """`object ClientMsgs` 里 `.put("type", "x")` 的声明集合（= Android 实际发出的 type）。"""
    out: dict[str, str] = {}
    for path in ANDROID_PROTOCOL_SOURCES:
        text = _strip_comments(_read(path))
        for m in re.finditer(r"object ClientMsgs\s*\{", text):
            start = m.end() - 1
            block = _brace_block(text, start)
            for hit in re.finditer(r'\.put\(\s*"type"\s*,\s*"([^"]+)"', block):
                line = text[:start + hit.start()].count("\n") + 1
                out[hit.group(1)] = f"{_rel(path)}:{line}"
    return out


def _web_client_declared() -> dict[str, str]:
    """`ClientMsg` 联合体成员接口里的 `type: "x"` 字面量（声明集合，不是整文件子串）。"""
    out: dict[str, str] = {}
    for path in WEB_SOURCES:
        text = _strip_comments(_read(path))
        m = re.search(r"export type ClientMsg\s*=\s*(.*?);", text, re.S)
        if not m:
            continue
        for name in re.findall(r"\b(\w+Msg)\b", m.group(1)):
            body = re.search(rf"export interface {name}\s*\{{(.*?)\}}", text, re.S)
            if not body:
                continue
            t = re.search(r'type\s*:\s*"([^"]+)"', body.group(1))
            if t:
                line = text[:body.start(1) + t.start()].count("\n") + 1
                out[t.group(1)] = f"{_rel(path)}:{line}"
    return out


def _ts_mask_decl_bodies(text: str) -> str:
    """抹掉 `interface X { … }` / `class X { … }` 的声明体。

    `type:` 在声明体里是类型注解（`interface AudioHeader { type: "audio"; … }`），
    不是对象字面量；不抹掉就会把下行帧头当成 c2s 消息报红。
    """
    out = text
    for m in list(re.finditer(r"\b(?:interface|class|enum)\s+\w+(?:\s*<[^>{]*>)?\s*\{", out)):
        block = _brace_block(out, m.end() - 1)
        if block:
            start = m.end() - 1
            out = out[:start] + _blank(block) + out[start + len(block):]
    return out


def _ts_type_literals() -> dict[str, list[str]]:
    """Web 源码里**所有**对象字面量的 `type: "<字面量>"`（不要求紧跟 `sendJson`）。

    旧实现只认 `sendJson({` 与 `sock.send(JSON.stringify({`：于是
    `const PROBE = {type:"x"}; sendJson(PROBE)` 全量漏扫，新加的 .ts 文件也漏扫。
    """
    out: dict[str, list[str]] = {}
    for path in WEB_SOURCES:
        text = _ts_mask_decl_bodies(_strip_comments(_read(path)))
        rel = _rel(path)
        for hit in re.finditer(r'\btype\s*:\s*"([^"]+)"', text):
            out.setdefault(hit.group(1), []).append(
                f"{rel}:{text[:hit.start()].count(chr(10)) + 1}")
    return out


def _ts_unresolved_send_types() -> list[str]:
    """发送点的 `type` 不是字符串字面量（如 `sendJson({type: EVT})`）→ fail-closed。"""
    hits: list[str] = []
    for path in WEB_SOURCES:
        text = _ts_mask_decl_bodies(_strip_comments(_read(path)))
        rel = _rel(path)
        for m in re.finditer(r"\bsendJson\s*\(|\bsend\s*\(\s*JSON\.stringify\s*\(", text):
            if re.search(r"\bfunction\s+$", text[max(0, m.start() - 20):m.start()]):
                continue                          # sendJson 自身的函数声明
            j = m.end()
            while j < len(text) and text[j] in " \t\r\n":
                j += 1
            if j >= len(text) or text[j] != "{":
                continue                          # 实参是变量，由字面量全量扫覆盖
            for t in re.finditer(r"\btype\s*:\s*([^,}\n]+)", _brace_block(text, j)):
                if not t.group(1).strip().startswith(("'", '"')):
                    hits.append(f"{rel}:{text[:j].count(chr(10)) + 1}")
    return hits


def _query_token_users() -> list[str]:
    """源码里仍从 query 取 token 的位置（P1-1：长期 token 不得进 URL）。

    用 AST 而不是「先剥注释再正则」：`n = 4 // 2; token = request.query.get("token")`
    被旧的 `//[^\n]*` 整段抹平，断言 7 直接旁路（实测 exit=0）。
    """
    hits: list[str] = []
    for path in sorted(GATEWAY_DIR.glob("*.py")):
        tree = _parse_py(path)
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                    and node.func.attr == "get" and node.args):
                continue
            arg0 = node.args[0]
            if not (isinstance(arg0, ast.Constant) and arg0.value == "token"):
                continue
            recv = node.func.value
            recv_name = (recv.attr if isinstance(recv, ast.Attribute)
                         else recv.id if isinstance(recv, ast.Name) else "")
            if recv_name != "query":
                continue
            hits.append(f"{_rel(path)}:{node.lineno}")
    return hits


def _web_header_fields(text: str) -> set[str]:
    """下行帧头字段：AudioHeader / MediaHeader 两个接口的键名并集。"""
    fields: set[str] = set()
    for name in ("AudioHeader", "MediaHeader"):
        m = re.search(rf"interface {name}\s*\{{(.*?)\}}", text, re.S)
        if m:
            fields |= set(re.findall(r"(\w+)\s*[?:]", m.group(1)))
    return fields


def _hello_fields(platform: str, text: str) -> set[str]:
    return _hello_kotlin_fields(text) if platform == "android" else _hello_ts_fields(text)


def main() -> int:
    contract_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_CONTRACT
    try:
        contract = yaml.safe_load(contract_path.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"[protocol-check] yaml 解析失败: {e}", file=sys.stderr)
        return 1
    if not isinstance(contract, dict):
        print("[protocol-check] 顶层不是 mapping", file=sys.stderr)
        return 1

    texts = {p: {k: "\n".join(_read(x) for x in v) for k, v in src.items()}
             for p, src in SOURCES.items()}
    s2c = contract.get("s2c") or {}
    events = list(s2c.get("events") or [])
    web_only = list(s2c.get("events_web_only") or [])
    c2s = contract.get("c2s") or {}
    constants = contract.get("constants") or {}
    binary = contract.get("binary") or {}
    platforms = contract.get("platforms") or {}
    auth = contract.get("auth") or {}
    errors: list[str] = []

    # 1) S→C 事件名 + 未知事件丢弃（web_only 事件只要求 Web 端声明）
    #    两端都从「事件清单」的**结构**取集合，不再整文件子串匹配（注释里的名字不算）。
    android_events = _android_event_branches(texts["android"]["events"])
    web_events = _web_known_types(texts["web"]["events"])
    if not events:
        errors.append("s2c.events 为空")
    if not android_events:
        errors.append("android 事件 when 分支没解析到（检查器失效）")
    for p, found in (("android", android_events), ("web", web_events)):
        need = events + (web_only if p == "web" else [])
        missing = [e for e in need if e not in found]
        if missing:
            src = _rel(EVENTS_KT) if p == "android" else _rel(WEB_PROTOCOL_TS)
            errors.append(f"s2c 事件在 {p} 缺失：{', '.join(missing)}（{src}）")
    if not re.search(r"else\s*->\s*null", _strip_comments(texts["android"]["events"])):
        errors.append("android 未知事件未丢弃（缺 else -> null）")
    if not re.search(r"KNOWN_EVENT_TYPES\.has\(t\)", texts["web"]["events"]):
        errors.append("web 未知事件未按 KNOWN_EVENT_TYPES 丢弃")

    # 2) C→S 消息：结构断言（旧实现整文件子串匹配，注释/无关联合类型都会冒充发送点）
    #    - 实际发送集合 ⊆ 契约（客户端不得发服务端没声明的消息）
    #      web 侧取**对象字面量全量**（常量间接、新加的文件同样要扫到），
    #      非协议字面量（如 Blob 的 MIME）走契约 lints 白名单，不写死在检查器里。
    #    - 契约（该平台未禁用）⊆ 声明集合（声明漏了，发送点迟早写错）
    allowed_literals = set((contract.get("lints") or {})
                           .get("web_non_protocol_type_literals") or [])
    for p in texts:
        if p == "web":
            declared = _web_client_declared()
            sent = _ts_type_literals()
        else:
            declared = _kotlin_client_types()
            sent = {k: [v] for k, v in declared.items()}
        for name, locs in sorted(sent.items()):
            if name in c2s or (p == "web" and name in allowed_literals):
                continue
            errors.append(f"{p} 出现 c2s 未声明的 type 字面量 {name!r}：{', '.join(locs)}")
        for name, spec in c2s.items():
            cap = (spec or {}).get("capability")
            allowed = cap is not None and platforms.get(p, {}).get(cap) is False
            if not allowed and name not in declared:
                errors.append(f"c2s 消息 {name!r} 在 {p} 未声明"
                              f"（若该端本来就不支持，请在 platforms.{p}.{cap or '<能力>'} 声明 false）")
    for loc in _ts_unresolved_send_types():
        errors.append(f"web 发送点的 type 不是字符串字面量（检查器不认识，fail-closed）：{loc}")

    # 3) 常量值一致（P2：只认 const/val 声明行，注释已剔除）
    for name, want in constants.items():
        got: dict[str, float] = {}
        for p, text in texts.items():
            v = _const_value(text["wire"], name)
            if v is None:
                errors.append(f"常量 {name} 在 {p} 缺失（须写成 const/val 声明行）")
                continue
            got[p] = v
        for p, v in got.items():
            if abs(v - float(want)) > 1e-9:
                errors.append(f"常量 {name} 不一致：契约={want} {p}={v}")

    # 3b) 上行帧长不变量：两端 FRAME_SAMPLES 都 == sample_rate × frame_ms / 1000
    #     数值分居客户端源码与 config.yaml，没有任何一端会在改坏时自己红。
    #     统一入口：两端走同一个循环、同一个真源，新增平台只加一行平台名。
    audio_in = _audio_in_config()
    rate, frame_ms = audio_in.get("sample_rate"), audio_in.get("frame_ms")
    if not isinstance(rate, int) or not isinstance(frame_ms, int) or frame_ms <= 0:
        errors.append(f"config.yaml audio.in 缺整数 sample_rate / frame_ms：{audio_in!r}")
    else:
        want = rate * frame_ms / 1000
        for p in ("android", "web"):
            samples = _const_value(texts[p]["wire"], "FRAME_SAMPLES")
            if samples is None:
                errors.append(f"常量 FRAME_SAMPLES 在 {p} 缺失（须写成 const/val 声明行）")
            elif abs(samples - want) > 1e-9:
                errors.append(
                    f"上行帧长不一致：{p} FRAME_SAMPLES={samples:g} ≠ "
                    f"{_rel(CONFIG_YAML)} audio.in {rate}Hz × {frame_ms}ms = {want:g}"
                    f"（改一侧必须同时改另一侧）")

    # 4) hello 字段集
    declared = set((c2s.get("session.hello") or {}).get("required") or [])
    declared |= set((c2s.get("session.hello") or {}).get("optional") or [])
    if not declared:
        errors.append("c2s.hello 未声明 required/optional")
    for p, text in texts.items():
        found = _hello_fields(p, text["hello"])
        extra = sorted(found - declared)
        if extra:
            errors.append(f"hello 在 {p} 出现契约未声明字段：{', '.join(extra)}")
        missing = [f for f in ((c2s.get("session.hello") or {}).get("required") or [])
                   if f not in found]
        if missing:
            errors.append(f"hello.required 在 {p} 缺失：{', '.join(missing)}")

    # 5) 二进制帧头 + last 缺省语义
    header = list(binary.get("header") or [])
    if not header:
        errors.append("binary.header 为空")
    for p, text in texts.items():
        if p == "web":
            found_header = _web_header_fields(text["wire"])
        else:
            found_header = set(re.findall(r'"(type|gen|seq|sentence|mime|last|part|name)"',
                                         text["wire"]))
        missing = [f for f in header if f not in found_header]
        if missing:
            errors.append(f"二进制帧头在 {p} 缺失：{', '.join(missing)}")
    if binary.get("last_default") is True:
        if "else true" not in texts["android"]["wire"]:
            errors.append("android last 缺省不是 true")
        if "!== false" not in texts["web"]["wire"]:
            errors.append("web last 缺省不是 true（应写 last !== false）")

    # 6) platforms 声明为 true 的能力必须在源码里真有落点
    for p, caps in platforms.items():
        for cap, declared_on in (caps or {}).items():
            if declared_on is not True:
                continue
            if cap == "session_restore":
                # P2：会话恢复不是「文件里出现过 history 这个词」，而是 hello 真的带了字段
                found = _hello_fields(p, texts[p]["hello"])
                lack = [f for f in ("session_id", "history") if f not in found]
                if lack:
                    errors.append(f"platforms.{p}.session_restore=true 但 hello 未赋值：{', '.join(lack)}")
                continue
            symbols = CAPABILITY_SYMBOLS.get(cap)
            if symbols is None:
                errors.append(f"platforms.{p}.{cap} 是未知能力位（检查器没定义对应符号）")
                continue
            text = texts[p]["events"] + texts[p]["hello"] + texts[p]["wire"]
            missing = [s for s in symbols if s not in text]
            if missing:
                errors.append(f"platforms.{p}.{cap}=true 但源码缺符号：{', '.join(missing)}")

    # 7) 长期 token 不得进 URL：契约声明 forbidden_in_url → 服务端源码不得 query 取 token
    if auth.get("forbidden_in_url") is True:
        users = _query_token_users()
        if users:
            errors.append(f"auth.forbidden_in_url=true 但源码仍从 query 取 token：{', '.join(users)}")

    # 8) 反向断言：服务端下行的每个 type 字面量都必须都在契约里（不得私自新增事件）
    sent, unrecognized = _server_event_types()
    if unrecognized:
        errors.append("服务端下行事件写法检查器不认识（fail-closed，请改成字面量或登记契约）："
                      + "；".join(unrecognized))
    if not sent:
        errors.append("服务端一个下行 JSON 事件都没扫到（检查器失效，请核对 SESSION_DIR/GATEWAY_DIR）")
    unknown = sorted(set(sent) - set(events) - set(web_only))
    if unknown:
        detail = "；".join(f"{e}（{', '.join(sent[e])}）" for e in unknown)
        errors.append(f"服务端发了契约未声明的事件：{detail}")

    # 9) P2：switch(msg.type) 的 case 集合 ↔ KNOWN_EVENT_TYPES 双向等值
    known = web_events
    cases = _web_switch_cases(texts["web"]["events"])
    if not known:
        errors.append("web KNOWN_EVENT_TYPES 没解析到（事件闸失效）")
    if not cases:
        errors.append("web switch(msg.type) 的 case 没解析到")
    extra_cases = sorted(cases - known)
    missing_cases = sorted(known - cases)
    if extra_cases:
        errors.append(f"web switch 处理了 KNOWN_EVENT_TYPES 之外的 case：{', '.join(extra_cases)}")
    if missing_cases:
        errors.append(f"web KNOWN_EVENT_TYPES 声明但 switch 没 case：{', '.join(missing_cases)}")
    undeclared = sorted(known - set(events) - set(web_only))
    if undeclared:
        errors.append(f"web KNOWN_EVENT_TYPES 含契约未声明的事件：{', '.join(undeclared)}")

    if errors:
        for e in errors:
            print(f"[protocol-check] FAIL: {e}", file=sys.stderr)
        return 1
    print(f"[protocol-check] ok: {contract_path.name} 事件/消息/常量/帧长/hello/帧头/能力位/鉴权/服务端事件集 一致")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
