"""一轮对话的耗时打点（服务器侧四段 + 总耗时）。

口径：`eou=0` 是起轮（≈用户说完 / 打字落下），其余是相对它的毫秒数——
`asr` 文本定稿、`ttft` 首个文本分片、`tts` 首个音频分片、`play` 首帧下行。
缺项打 `-`（被打断 / 没出字 / 没出音都能直接看出断在哪一环）。

不是监控系统：不引 telemetry、不落盘、不加接口，只在轮末由调用方拼一行日志
（`docs/2026-11-08-日志与观测-事件表.md` §2.2）。同名只认第一次——首字/首字节
必须是第一个分片，后到的分片不覆盖。
"""
from __future__ import annotations

import time

#: 打印顺序即排查顺序；`eou` 恒为 0，不参与扫描。
STAGES = ("asr", "ttft", "tts", "play")


class TurnTrace:
    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._t0 = clock()
        self._marks: dict[str, float] = {}

    def mark(self, name: str) -> None:
        """记一个时间点；同名只认第一次。"""
        self._marks.setdefault(name, self._clock())

    def ms(self, name: str) -> int | None:
        at = self._marks.get(name)
        return None if at is None else int((at - self._t0) * 1000)

    def line(self) -> str:
        """`eou=0 asr=180 ttft=632 tts=863 play=922 total=1110`（缺项 `-`）。"""
        parts = ["eou=0"]
        for name in STAGES:
            value = self.ms(name)
            parts.append(f"{name}={'-' if value is None else value}")
        parts.append(f"total={int((self._clock() - self._t0) * 1000)}")
        return " ".join(parts)
