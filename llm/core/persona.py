"""persona 注入裁决（auto 按 provider STATE；client/server 为显式调试开关）。

人设正文**只存一份**：`llm/persona/<profile>.md`。config 只写 profile 名，
三份 config（B 档 / A 档 / local）不再各自维护同一段文本。
"""
from __future__ import annotations

import re
from pathlib import Path

#: 仓库根（本文件 = <repo>/llm/core/persona.py）。
_ROOT = Path(__file__).resolve().parents[2]
#: 人设正文目录：文件名 = profile 名 + .md。
PROFILE_DIR = _ROOT / "llm" / "persona"

_NAME_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def resolve_mode(inject, state: str) -> str:
    """`inject` 配置 → 实际模式（client / server）。

    `auto`（缺省）= 按档位裁决：服务端持上下文的档位（state=server）不注入，
    其余档位（stateless）由本服务注入。显式 client/server 仍然优先，供调试用。
    """
    mode = str(inject or "auto").strip().lower() or "auto"
    if mode == "auto":
        return "server" if state == "server" else "client"
    return mode


def read_profile(name: str) -> str:
    """按 profile 名读人设正文；**文件缺失/为空一律抛错，绝不静默返回空串**。"""
    name = str(name or "").strip()
    if not _NAME_RE.match(name):
        raise ValueError(f"人设 profile 名非法：{name!r}（只允许字母/数字/下划线/连字符）")
    path = PROFILE_DIR / f"{name}.md"
    if not path.is_file():
        raise ValueError(f"人设 profile {name!r} 文件不存在：{path}")
    text = path.read_text(encoding="utf-8").strip()
    if not text:
        raise ValueError(f"人设 profile {name!r} 文件为空：{path}")
    return text


def _resolve(cfg: dict, state: str) -> tuple[str, dict]:
    """返回（要注入的正文, 裁决元信息）。元信息只含档位/名字/字数/结论，**不含正文**。"""
    p = cfg.get("persona") or {}
    raw = p.get("inject", "auto")
    raw_s = str(raw or "").strip().lower()
    source = "auto" if raw_s in ("", "auto") else "explicit"
    mode = resolve_mode(raw, state)
    if mode == "server":
        reason = "auto 裁决→server 档（由服务端提供）" if source == "auto" \
            else "显式 server（调试开关）"
        return "", {"mode": mode, "source": source, "profile": "", "chars": 0,
                    "injected": False, "conclusion": "由服务端提供", "reason": reason}

    name = str(p.get("profile") or "").strip()
    if name:
        text = read_profile(name)
    else:
        # 兼容旧写法：没配 profile 时仍可读行内 system_prompt（不新增行为）。
        text = (p.get("system_prompt") or "").strip()
    if not text:
        reason = "auto 裁决→stateless 档，但未配置人设" if source == "auto" \
            else "显式 client（调试开关），但未配置人设"
        return "", {"mode": mode, "source": source, "profile": "", "chars": 0,
                    "injected": False, "conclusion": "无人设可注入", "reason": reason}
    reason = "auto 裁决→stateless 档（本地注入）" if source == "auto" \
        else "显式 client（调试开关）"
    return text, {"mode": mode, "source": source, "profile": name, "chars": len(text),
                  "injected": True, "conclusion": "已注入", "reason": reason}


def persona_text(cfg: dict, state: str = "stateless") -> str:
    """cfg = llm 段；返回要注入的 system prompt（server 档为空串）。"""
    return _resolve(cfg, state)[0]


def persona_decision(cfg: dict, state: str = "stateless") -> dict:
    """裁决元信息，供日志/自检用；**不返回正文**，避免人设被误打进日志。"""
    return _resolve(cfg, state)[1]


def build_messages(cfg: dict, history: list[dict], state: str = "stateless",
                   turn_note: str | None = None) -> list[dict]:
    """人设 system + 历史；`turn_note` 只是**本次请求**附带的临时提示。

    提示拼在 system 末尾（没有 system 就单独成一条），不写进 `history`，
    所以既当轮生效、又不会进入长期上下文。
    """
    p = persona_text(cfg, state)
    note = (turn_note or "").strip()
    if note:
        p = f"{p}\n\n{note}" if p else note
    msgs = ([{"role": "system", "content": p}] if p else []) + list(history)
    return msgs
