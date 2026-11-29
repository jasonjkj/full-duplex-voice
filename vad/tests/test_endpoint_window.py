"""判停双窗口单测（二期-3）：VAD 只管物理量，语义判据由外部注入。

窗口语义：
  - 注入判据 + `mode=off` → 静音满 `endpoint_min_ms` 问一次判据，真则收句；
    否则等到 `endpoint_max_ms` 兜底收句（永不卡死）。
  - 未注入判据 / guard 档（AI 出声·思考期）→ 仍走 `silence_ms` 单窗，行为与改造前一致。
"""
import numpy as np

from vad.bff import create

FRAME = 320  # 20ms @16k


def sine(n, amp=0.2):
    t = np.arange(n) / 16000.0
    return (amp * np.sin(2 * np.pi * 440 * t) * 32767).astype(np.int16)


def silence(n):
    return np.zeros(n, dtype=np.int16)


def feed(vad, samples, guard=False):
    out = []
    for pos in range(0, len(samples), FRAME):
        out.append(vad.push(samples[pos:pos + FRAME], barge_guard=guard))
    return out


def _make(**over):
    cfg = {"endpoint_min_ms": 500, "endpoint_max_ms": 3000, "silence_ms": 800}
    cfg.update(over)
    return create({"provider": "energy", "providers": {"energy": cfg}})


def _end_index(result):
    return next((i for i, (e, _) in enumerate(result) if e == "end"), None)


def test_judge_true_ends_at_min_window():
    """判据说「说完了」→ 下限 500ms（25 帧）就收句，不等 silence_ms=800。"""
    vad = _make()
    vad.set_endpoint_judge(lambda: True)
    feed(vad, silence(200 * FRAME))          # 压低噪声基线
    feed(vad, sine(20 * FRAME))              # 起句
    r = feed(vad, silence(30 * FRAME))
    assert _end_index(r) == 24               # 第 25 帧（500ms）判停


def test_judge_false_holds_until_max_window():
    """判据说「还没说完」→ 500ms 不收，等上限 3000ms（150 帧）。"""
    vad = _make()
    vad.set_endpoint_judge(lambda: False)
    feed(vad, silence(200 * FRAME))
    feed(vad, sine(20 * FRAME))
    r = feed(vad, silence(100 * FRAME))      # 2000ms
    assert _end_index(r) is None
    r = feed(vad, silence(60 * FRAME))       # 累计 3200ms
    assert _end_index(r) is not None


def test_judge_exception_degrades_to_min_window():
    """判据自身抛错 → 退回下限收句（宁可早收，不许卡到上限）。"""
    def boom():
        raise RuntimeError("judge bug")

    vad = _make()
    vad.set_endpoint_judge(boom)
    feed(vad, silence(200 * FRAME))
    feed(vad, sine(20 * FRAME))
    r = feed(vad, silence(30 * FRAME))
    assert _end_index(r) == 24


def test_judge_without_information_falls_back_to_silence_ms():
    """判据返回 None（ASR 还没出字）→ 退回 silence_ms=800（40 帧），不许提前到 500。"""
    vad = _make()
    vad.set_endpoint_judge(lambda: None)
    feed(vad, silence(200 * FRAME))
    feed(vad, sine(20 * FRAME))
    r = feed(vad, silence(30 * FRAME))       # 600ms：过了下限但没有信息 → 不收
    assert _end_index(r) is None
    r = feed(vad, silence(10 * FRAME))       # 累计 800ms → 按 silence_ms 收句
    assert _end_index(r) == 9


def test_no_judge_keeps_silence_ms_window():
    """未注入判据（非流式 ASR）→ 与改造前完全一致：silence_ms=800（40 帧）。"""
    vad = _make()
    feed(vad, silence(200 * FRAME))
    feed(vad, sine(20 * FRAME))
    r = feed(vad, silence(30 * FRAME))       # 600ms < 800ms
    assert _end_index(r) is None
    r = feed(vad, silence(10 * FRAME))       # 累计 800ms
    assert _end_index(r) == 9


def test_guard_mode_ignores_double_window():
    """AI 出声/思考期（guard 档）不启用双窗：判据恒真也仍按 silence_ms 收句。

    打断链路 2026-11-08 刚实测调好，本轮不许改它的判停行为。
    """
    vad = _make()
    vad.set_endpoint_judge(lambda: True)
    feed(vad, silence(200 * FRAME), guard="soft")
    feed(vad, sine(20 * FRAME), guard="soft")
    r = feed(vad, silence(30 * FRAME), guard="soft")   # 600ms < 800ms
    assert _end_index(r) is None
    r = feed(vad, silence(10 * FRAME), guard="soft")   # 累计 800ms
    assert _end_index(r) == 9


def test_trace_records_reason_and_hold():
    """日志可定位：收句打 by=semantic / 从下限放行时打一条 hold（真机调参靠它）。"""
    vad = _make()
    events = []
    vad.set_trace(lambda kind, **f: events.append((kind, f)))
    calls = {"n": 0}

    def judge():
        calls["n"] += 1
        return False

    vad.set_endpoint_judge(judge)
    feed(vad, sine(20 * FRAME))
    feed(vad, silence(40 * FRAME))           # 800ms：过下限但未到上限
    kinds = [k for k, _ in events]
    assert kinds.count("hold") == 1, "同一句只打一条 hold，不逐帧刷屏"
    hold = next(f for k, f in events if k == "hold")
    assert {"silence_ms", "max_ms"} <= set(hold)
    feed(vad, silence(120 * FRAME))          # 累计 3200ms → 上限收句
    end = next(f for k, f in events if k == "end")
    assert end["by"] == "max"


def test_endpoint_reset_between_utterances():
    """hold 打点每句一次：下一句重新从下限开始（不是整个会话只打一条）。"""
    vad = _make()
    events = []
    vad.set_trace(lambda kind, **f: events.append((kind, f)))
    vad.set_endpoint_judge(lambda: False)
    for _ in range(2):
        feed(vad, sine(20 * FRAME))
        feed(vad, silence(160 * FRAME))      # 每句都撞上限
    assert [k for k, _ in events].count("hold") == 2
