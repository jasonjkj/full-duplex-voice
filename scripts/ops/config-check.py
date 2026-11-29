#!/usr/bin/env python3
"""config.yaml 离线体检：yaml.safe_load + provider 指针完整性 + ${ENV} 解析检查。

用法：python3 scripts/ops/config-check.py [config 路径]   退出码 0=通过。
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402

_ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")
POINTER_SECTIONS = ("vad", "asr", "llm", "tts")
# llm.gateway / vad.silero 等为预留位：未启用时其 ${ENV} 不强制存在
OPTIONAL_PROVIDERS = {("llm", "gateway"), ("vad", "silero")}


def _env_refs(node, path="$"):
    """递归收集 (yaml 路径, 变量名, 是否有默认值)。"""
    out = []
    if isinstance(node, str):
        for m in _ENV_RE.finditer(node):
            out.append((path, m.group(1), m.group(2) is not None))
    elif isinstance(node, dict):
        for k, v in node.items():
            out += _env_refs(v, f"{path}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node):
            out += _env_refs(v, f"{path}[{i}]")
    return out


def main() -> int:
    cfg_path = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "config.yaml"
    errors: list[str] = []

    try:
        cfg = yaml.safe_load(cfg_path.read_text(encoding="utf-8"))
    except Exception as e:
        print(f"[config-check] yaml 解析失败: {e}", file=sys.stderr)
        return 1
    if not isinstance(cfg, dict):
        print("[config-check] 顶层不是 mapping", file=sys.stderr)
        return 1

    # 1) provider 指针完整性（fail-closed）
    for sec in POINTER_SECTIONS:
        sec_cfg = cfg.get(sec) or {}
        ptr = sec_cfg.get("provider")
        table = sec_cfg.get("providers") or {}
        if not ptr:
            errors.append(f"{sec}.provider 缺失")
        elif ptr not in table:
            errors.append(f"{sec}.provider 指向 {ptr!r}，但 {sec}.providers 中没有该项")
        for name, entry in table.items():
            if not isinstance(entry, dict):
                errors.append(f"{sec}.providers.{name} 不是 mapping")

    # 2) 现役 provider 的 ${ENV} 必须可解析（缺默认值且 env 缺失 → 报错）
    for sec in POINTER_SECTIONS:
        sec_cfg = cfg.get(sec) or {}
        for name, entry in (sec_cfg.get("providers") or {}).items():
            if not isinstance(entry, dict):
                continue
            active = name == sec_cfg.get("provider")
            enabled = entry.get("enabled", True) is not False
            if not active or not enabled:
                if (sec, name) in OPTIONAL_PROVIDERS:
                    continue
            for path, var, has_default in _env_refs(entry, f"{sec}.providers.{name}"):
                if not has_default and not __import__("os").environ.get(var):
                    errors.append(f"{path}: 环境变量 {var} 未设置且无默认值")

    # 3) 全局其余 ${ENV} 引用（token 有 :- 默认值，正常应无报错）
    for path, var, has_default in _env_refs(cfg.get("service", {}), "service"):
        if not has_default and not __import__("os").environ.get(var):
            errors.append(f"{path}: 环境变量 {var} 未设置且无默认值")

    if errors:
        for e in errors:
            print(f"[config-check] FAIL: {e}", file=sys.stderr)
        return 1
    print(f"[config-check] ok: {cfg_path.name} 指针完整、${{ENV}} 可解析")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
