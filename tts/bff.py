"""tts 域统一入口：create(cfg) 装配引擎 + CLI（speak --text / chain / selftest）。"""
from __future__ import annotations

import asyncio
import sys

from .core.clean import clean_for_tts
from .core.engine import TtsEngine
from .core.pipeline import stream_synth

__all__ = ["create", "TtsEngine", "clean_for_tts", "stream_synth"]


def create(cfg: dict, **kw) -> TtsEngine:
    return TtsEngine(cfg, **kw)


async def _cli(argv: list[str]) -> int:
    cmd = argv[0] if argv else "chain"
    if cmd == "selftest":
        eng = create({"provider": "fake", "providers": {"fake": {"type": "fake"}}})
        data = await eng.synthesize("测试一句")
        assert data and data.startswith(b"\xff\xfb"), data
        assert await eng.synthesize("***```") is None  # 清洗后为空
        print("[tts] selftest ok")
        return 0
    from common import env
    env.load_env()
    cfg = env.load_config()
    eng = create(cfg["tts"], cache_dir=env.service_home(cfg) / "cache" / "tts")
    if cmd == "chain":
        print(eng.chain_status())
        return 0
    if cmd == "speak" and "--text" in argv:
        text = argv[argv.index("--text") + 1]
        data = await eng.synthesize(text)
        if data is None:
            print("[tts] 全链失败", file=sys.stderr)
            return 1
        print(f"[tts] {len(data)}B mp3")
        return 0
    print(__doc__, file=sys.stderr)
    return 2


def main(argv: list[str] | None = None) -> int:
    return asyncio.run(_cli(list(sys.argv[1:] if argv is None else argv)))


if __name__ == "__main__":
    raise SystemExit(main())
