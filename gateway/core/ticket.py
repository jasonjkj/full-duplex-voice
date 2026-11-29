"""一次性 WS ticket（A1：token 不进 URL）。

浏览器 WebSocket 无法设置 `Authorization` 头，历史做法是把长期 token 拼进 `?token=`，
于是 token 会留在浏览器历史、代理日志与 Referer 里（违反 BRD「token 不进 URL」）。

做法：Web 先 `POST /api/ws-ticket`（`Authorization: Bearer <token>`）换一张短票，
再 `wss://.../ws?ticket=<短票>` 建链。票面随机、单次使用、默认 30s 过期；
内存态、进程重启即清空 —— 不落盘、不引入账号体系，也不与长期 token 建立可逆映射。
"""
from __future__ import annotations

import secrets
import time

DEFAULT_TTL_S = 30
MIN_TTL_S = 1
MAX_TTL_S = 300
# 票据池硬上限：并发换票风暴（脚本刷接口 / 重连风暴）不得把内存吃穿。
MAX_TICKETS = 64


class TicketLimitError(RuntimeError):
    """票据池满：拒绝签发（调用方回 429，客户端按临时故障退避）。"""


class TicketStore:
    """内存一次性票据池。`clock` 可注入，便于单测控制过期。"""

    def __init__(
        self,
        ttl_s: float = DEFAULT_TTL_S,
        clock=time.monotonic,
        max_tickets: int = MAX_TICKETS,
    ) -> None:
        # ttl 来自配置：夹到 [1s, 300s]，避免配成 0（永远过期）或 1 天（票面长驻内存）。
        self.ttl_s = max(MIN_TTL_S, min(float(ttl_s), MAX_TTL_S))
        # 上限来自配置：契约承诺「硬上限 64」，配成天文数字也夹回 MAX_TICKETS，兜底不被配置关掉。
        self.max_tickets = min(MAX_TICKETS, max(1, int(max_tickets)))
        self._clock = clock
        self._tickets: dict[str, float] = {}   # ticket -> 过期时刻（monotonic）

    def _purge(self, now: float) -> None:
        for t, exp in list(self._tickets.items()):
            if exp <= now:
                self._tickets.pop(t, None)

    def issue(self) -> str:
        """签一张新票（调用方已完成 Bearer 校验）。先清过期票，再判硬上限。"""
        now = self._clock()
        self._purge(now)
        if len(self._tickets) >= self.max_tickets:
            raise TicketLimitError(f"票据池已满（{self.max_tickets} 张）")
        ticket = secrets.token_urlsafe(24)
        self._tickets[ticket] = now + self.ttl_s
        return ticket

    def consume(self, ticket: str) -> bool:
        """校验并立即作废（单次使用）。过期票同样被移除，且不算通过。"""
        if not ticket:
            return False
        exp = self._tickets.pop(ticket, None)
        if exp is None:
            return False
        return exp > self._clock()

    def __len__(self) -> int:
        return len(self._tickets)
