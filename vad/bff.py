"""vad 域统一入口：create(cfg) 装配 provider + CLI selftest（合成样本双面测）。

provider 注册与 asr/tts 同构：**插文件即注册**。约定 `vad/providers/<name>.py`
暴露 `create(entry)`，返回实现 `vad.core.base.Vad` 的对象；引擎不认识任何具体名字，
所以新增 VAD 只需丢一个文件，这里零改动（不做 `if name == "xxx"` 硬分支）。

参数默认值只有一个来源（`vad/core/params.py`）：`selftest` 打印的出处与线上装配
走的是同一条 `resolve_params()` 路径，不存在「DEFAULTS 单独喂给自检」的第二入口。
"""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

#: 老硬编码表：仅兼容「provider 名 != 模块名」的历史遗留。
#: 新 provider 不需要登记 —— `_resolve_module()` 按 `providers/` 目录自动发现。
TYPE_MODULES: dict[str, str] = {}


def _discover_provider_modules() -> dict[str, str]:
    """扫描本域 providers/ 目录：文件名即 provider 名（兼容连字符/下划线两种写法）。"""
    out: dict[str, str] = {}
    pdir = Path(__file__).resolve().parent / "providers"
    if not pdir.is_dir():
        return out
    for f in pdir.glob("*.py"):
        stem = f.stem
        if stem.startswith("_") or stem == "__init__":
            continue
        out.setdefault(stem, stem)
        out.setdefault(stem.replace("_", "-"), stem)
    return out


def _resolve_module(name: str) -> str | None:
    """provider 名 → 模块名。先查老表（历史命名），再查目录发现（对齐 asr 的解析顺序）。"""
    if name in TYPE_MODULES:
        return TYPE_MODULES[name]
    discovered = _discover_provider_modules()
    for key in (name, name.replace("-", "_"), name.replace("-", "_") + "_impl"):
        if key in discovered:
            return discovered[key]
    return None


def create(cfg: dict | None = None):
    """cfg = 整个 vad 段（含 provider 指针与 providers 注册表）；fail-closed。"""
    if not cfg:  # CLI 自检便利：无配置时用内置默认能量 VAD
        cfg = {"provider": "energy", "providers": {"energy": {}}}
    name = cfg.get("provider", "energy")
    table = cfg.get("providers") or {}
    if name not in table:
        raise ValueError(f"vad.provider 指向 {name!r}，providers 中没有该项")
    entry = table[name] or {}
    if entry.get("enabled", True) is False:
        raise ValueError(f"vad provider {name!r} 未启用（enabled: false）")
    module = _resolve_module(name)
    if module is None:
        raise ValueError(
            f"vad provider {name!r} 无实现"
            f"（vad/providers/ 里没有 {name.replace('-', '_')}.py；silero 等预留位需先放实现文件）")
    mod = importlib.import_module(f".providers.{module}", __package__)
    factory = getattr(mod, "create", None)
    if not callable(factory):
        raise ValueError(f"vad provider 模块 {module!r} 缺 create(entry) 入口")
    return factory(entry)


# ----------------------------------------------------------------- CLI
def _sine(n_samples: int, amp: float = 0.2, freq: float = 440.0):
    import numpy as np
    t = np.arange(n_samples) / 16000.0
    return (amp * np.sin(2 * np.pi * freq * t) * 32767).astype(np.int16)


def _selftest() -> int:
    import numpy as np
    vad = create()
    # 逐项打印「生效值 + 出处」：与线上装配同一条解析路径（实现把 Resolved 挂在实例上）
    resolved = getattr(vad, "resolved", None)
    if resolved is not None:
        print("[vad] selftest 生效参数（优先级 entry > config > fallback）:")
        for line in resolved.lines():
            print(f"[vad]   {line}")
    frame = 320
    events = []

    def feed(samples, guard=False):
        out = []
        for pos in range(0, len(samples), frame):
            out.append(vad.push(samples[pos:pos + frame], barge_guard=guard))
        return out

    # 1) 静音 → 正弦 400ms → 静音 800ms：应得 start→speech…→end
    feed(np.zeros(20 * frame, dtype=np.int16))
    r = feed(_sine(20 * frame))
    assert any(e == "start" for e, _ in r), r
    r = feed(np.zeros(40 * frame, dtype=np.int16))
    assert any(e == "end" for e, _ in r), r
    assert any(pcm is not None for _, pcm in r)
    events.append("sine start/end ok")

    # 2) 纯静音：全 idle，无事件（反面）
    vad.reset()
    r = feed(np.zeros(50 * frame, dtype=np.int16))
    assert all(e == "idle" for e, _ in r), r
    events.append("silence all-idle ok")

    # 3) 低于阈值的白噪声：不触发（反面）
    vad.reset()
    rng = np.random.default_rng(7)
    noise = (rng.standard_normal(60 * frame) * 0.001 * 32767).astype(np.int16)
    r = feed(noise)
    assert all(e == "idle" for e, _ in r), r
    events.append("low-noise no-trigger ok")

    # 4) barge_guard 双面：rms 介于 0.007/0.010 之间（sine rms=amp/√2），
    #    先喂 200 帧静音把噪声基线压低（thr = max(cfg, noise*3)）
    for guard, expect_start in ((False, True), (True, False)):
        vad.reset()
        feed(np.zeros(200 * frame, dtype=np.int16), guard=guard)
        r = feed(_sine(20 * frame, amp=0.012), guard=guard)
        got = any(e == "start" for e, _ in r)
        assert got == expect_start, (guard, r)
    events.append("barge_guard 双面 ok")

    print("[vad] selftest ok:", "; ".join(events))
    return 0


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] == "selftest":
        return _selftest()
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
