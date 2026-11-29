"""asr 域统一入口：create(cfg) 装配引擎 + CLI（warmup / state / transcribe / hotwords / selftest）。"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path

from .core.engine import AsrEngine, AsrNotReady, missing_requirements
from .core.filters import TextSource

__all__ = ["create", "AsrEngine", "AsrNotReady", "TextSource", "missing_requirements"]


def create(cfg: dict) -> AsrEngine:
    return AsrEngine(cfg)


def _load_cli_engine() -> AsrEngine:
    """CLI 壳：经 common env 引导读密钥 + config 装配（唯一入口）。"""
    from common import env
    env.load_env()
    cfg = env.load_config()
    return create(cfg["asr"])


async def _cli(argv: list[str]) -> int:
    cmd = argv[0] if argv else "state"
    eng = _load_cli_engine()
    if cmd == "state":
        print(f"[asr] provider={eng.provider_name} state={eng.state()}")
        return 0
    if cmd == "warmup":
        await eng.warmup()
        print(f"[asr] state={eng.state()}")
        return 0 if eng.state() == "ready" else 1
    if cmd == "hotwords":
        # 词表的唯一「出口」：看生效了哪些词、去哪了（不新增 HTTP 面，只读）。
        from .core import hotwords as hw
        word_dir = eng.bias_cfg["word_dir"]
        preset = hw.load_dir(Path(word_dir) if word_dir else None)
        manual = eng.bias_cfg["hotwords"]
        active = eng._word_list()
        print(f"[asr] words_enabled={eng.bias_cfg['words_enabled']} "
              f"enabled={eng.bias_cfg['enabled']} dir={word_dir}")
        print(f"[asr] 手填={len(manual)} 预制={len(preset)} 生效={len(active)}")
        print(f"[asr] 生效词表：{'、'.join(active) or '（空）'}")
        ctx = eng.build_corpus_context()
        print(f"[asr] 火山 corpus.context：{ctx if ctx else '（不发该字段）'}")
        print(f"[asr] whisper 专名段：{hw.to_prompt_words(active, eng.bias_cfg['max_chars']) or '（空）'}")
        return 0
    if cmd == "transcribe" and len(argv) == 2:
        await eng.warmup()
        pcm = Path(argv[1]).read_bytes()
        try:
            print(await eng.transcribe(pcm))
        except AsrNotReady as e:
            print(f"[asr] not ready: {e}", file=sys.stderr)
            return 1
        return 0
    print(__doc__, file=sys.stderr)
    return 2


def main(argv: list[str] | None = None) -> int:
    return asyncio.run(_cli(list(sys.argv[1:] if argv is None else argv)))


if __name__ == "__main__":
    raise SystemExit(main())
