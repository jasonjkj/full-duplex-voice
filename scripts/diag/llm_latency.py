"""首字延迟诊断（只读，不改任何链路）。

量的是**用户真正等的那段时间**：
  t_first_token   请求发出 → 收到第一个文本 delta（上游首字）
  t_first_sent    请求发出 → 分句器切出第一句（= 能进 TTS 的时刻，这才是「AI 开口」）
  t_total         请求发出 → 流结束

用法：
  python3 scripts/diag/llm_latency.py                 # 量 config 里所有启用的 provider
  python3 scripts/diag/llm_latency.py gateway ark      # 只量指定几个
  python3 scripts/diag/llm_latency.py gateway --rounds 5
"""
from __future__ import annotations

import asyncio
import importlib
import statistics
import sys
import time

from common import env

PROMPT = "用一句话说说今天适合做什么"


async def bench(name: str, llm_cfg: dict, rounds: int, prompt: str):
    cfg = dict(llm_cfg)
    cfg["provider"] = name
    try:
        llm = importlib.import_module("llm.bff").create(cfg)
    except Exception as e:
        print(f"{name:8s} 装配失败：{e}")
        return
    msgs = llm.build_messages([{"role": "user", "content": prompt}])
    splitter = llm.make_splitter(llm_cfg.get("sentence"))

    firsts, sents, totals = [], [], []
    for _ in range(rounds):
        t0 = time.monotonic()
        first = None
        sent = None
        chars = 0
        try:
            async for piece in llm.stream(msgs):
                chars += len(piece)
                if first is None and piece:
                    first = time.monotonic() - t0
                if sent is None and splitter.feed(piece):
                    sent = time.monotonic() - t0
        except Exception as e:
            print(f"{name:8s} 请求失败：{type(e).__name__}: {e}")
            await llm.close()
            return
        total = time.monotonic() - t0
        firsts.append(first or total)
        sents.append(sent or total)
        totals.append(total)
        splitter.final()
        await asyncio.sleep(0.2)
    await llm.close()

    def fmt(xs):
        return f"{statistics.median(xs):.2f}s"

    print(f"{name:8s} 首字 {fmt(firsts):>7s} | 首句 {fmt(sents):>7s} | "
          f"总 {fmt(totals):>7s} | 平均 {round(statistics.mean([len('') or 0 for _ in totals]) or 0)}"
          f" | 轮数 {rounds} | 模型 {llm.model or '?'}")


async def main(argv: list[str]) -> int:
    env.load_env()
    cfg = env.load_config()["llm"]
    table = cfg.get("providers") or {}
    rounds = 3
    names: list[str] = []
    for a in argv:
        if a == "--rounds":
            rounds = int(argv[argv.index(a) + 1])
        elif not a.startswith("--") and a in table:
            names.append(a)
    if not names:
        names = [n for n, e in table.items()
                 if n != "fake" and (e or {}).get("enabled", True) is not False]
    print(f"prompt: {PROMPT}   轮数: {rounds}")
    for n in names:
        await bench(n, cfg, rounds, PROMPT)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main(sys.argv[1:])))
