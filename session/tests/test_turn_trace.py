"""一轮耗时打点（#8 最小版）：四个点 + 一行汇总。

只验三件事：相对毫秒、缺项打 `-`、同名只认第一次（首个分片才算首字/首字节）。
"""
import pytest

from session.core.trace import TurnTrace


def test_marks_are_relative_ms_and_line_keeps_field_order():
    t = [100.0]
    tr = TurnTrace(clock=lambda: t[0])
    t[0] = 100.5
    tr.mark("asr")
    t[0] = 101.2
    tr.mark("ttft")
    assert tr.ms("asr") == 500
    assert tr.ms("ttft") == 1200
    t[0] = 101.9
    assert tr.line() == "eou=0 asr=500 ttft=1200 tts=- play=- total=1900"


def test_missing_mark_prints_dash_and_duplicate_keeps_first():
    t = [0.0]
    tr = TurnTrace(clock=lambda: t[0])
    t[0] = 0.2
    tr.mark("tts")
    t[0] = 0.9
    tr.mark("tts")          # 第二个分片不覆盖首字节
    assert tr.ms("tts") == 200
    assert tr.ms("play") is None
    assert "play=-" in tr.line()


@pytest.mark.parametrize("name", ["asr", "ttft", "tts", "play"])
def test_each_stage_is_independently_recorded(name):
    t = [0.0]
    tr = TurnTrace(clock=lambda: t[0])
    t[0] = 0.01
    tr.mark(name)
    assert tr.ms(name) == 10
