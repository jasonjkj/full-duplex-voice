"""llm 域统一入口：create(cfg) 装配引擎 + CLI（chat / providers / selftest）。"""
from __future__ import annotations

import asyncio
import sys

from .core.engine import LlmEngine
from .core.emotion_note import build as emotion_note
from .core.errors import ContextOverflowError, LlmError
from .core.splitter import SentenceSplitter

__all__ = ["create", "LlmEngine", "SentenceSplitter", "ContextOverflowError", "LlmError",
           "emotion_note"]


def create(cfg: dict) -> LlmEngine:
    return LlmEngine(cfg)


def _load_cli_engine() -> LlmEngine:
    from common import env
    env.load_env()
    cfg = env.load_config()
    return create(cfg["llm"])


async def _cli(argv: list[str]) -> int:
    cmd = argv[0] if argv else "providers"
    eng = _load_cli_engine()
    if cmd == "providers":
        from common import env
        table = (env.load_config()["llm"].get("providers") or {})
        for name, entry in table.items():
            mark = "*" if name == eng.provider_name else " "
            enabled = (entry or {}).get("enabled", True) is not False
            print(f" {mark} {name} (enabled={enabled})")
        return 0
    if cmd == "chat" and "--text" in argv:
        text = argv[argv.index("--text") + 1]
        messages = eng.build_messages([{"role": "user", "content": text}])
        try:
            async for piece in eng.stream(messages):
                print(piece, end="", flush=True)
        finally:
            await eng.close()
        print()
        return 0
    print(__doc__, file=sys.stderr)
    return 2


def main(argv: list[str] | None = None) -> int:
    return asyncio.run(_cli(list(sys.argv[1:] if argv is None else argv)))


if __name__ == "__main__":
    raise SystemExit(main())
