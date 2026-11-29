"""TicketStore 单测：单次使用 / 过期 / 清理 / 硬上限（不启动服务）。"""
import pytest

from gateway.core.ticket import MAX_TICKETS, TicketLimitError, TicketStore


def test_ticket_single_use():
    store = TicketStore(ttl_s=10, clock=lambda: 100.0)
    t = store.issue()
    assert store.consume(t) is True
    assert store.consume(t) is False       # 票已作废，第二次必失败


def test_ticket_expires():
    now = [100.0]
    store = TicketStore(ttl_s=5, clock=lambda: now[0])
    t = store.issue()
    now[0] = 106.0
    assert store.consume(t) is False
    assert len(store) == 0                 # 过期票消费时被移除


def test_ticket_issue_cleans_expired():
    now = [100.0]
    store = TicketStore(ttl_s=5, clock=lambda: now[0])
    store.issue()
    now[0] = 120.0
    store.issue()                          # 签发时顺手清理过期票
    assert len(store) == 1


def test_ticket_unknown_and_empty():
    store = TicketStore(ttl_s=10, clock=lambda: 100.0)
    assert store.consume("") is False
    assert store.consume("not-a-ticket") is False


def test_ticket_pool_hard_cap():
    """P1-2：池满拒绝签发（不是无限攒票），腾出（消费/过期）后才恢复。"""
    store = TicketStore(ttl_s=10, clock=lambda: 100.0, max_tickets=2)
    a, b = store.issue(), store.issue()
    with pytest.raises(TicketLimitError):
        store.issue()
    assert store.consume(a) is True          # 消费一张腾位
    assert store.issue()                          # 现在可以再签
    assert store.consume(b) is True


def test_ticket_ttl_is_clamped():
    """配置来的 ttl 夹到 [1, 300] 秒：0 会永远过期、1 天会让票面长驻内存。"""
    assert TicketStore(ttl_s=0).ttl_s == 1
    assert TicketStore(ttl_s=86400).ttl_s == 300


def test_ticket_max_tickets_is_clamped():
    """配置来的上限夹到 MAX_TICKETS：契约写「硬上限 64」，配成天文数字也只得 64。"""
    assert TicketStore(max_tickets=10**6).max_tickets == MAX_TICKETS
    assert TicketStore(max_tickets=0).max_tickets == 1
