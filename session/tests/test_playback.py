"""出声期搬家的契约（S2 第一笔：只搬家，零语义）。

行为等价由 `test_session.py` 既有的 playback 用例（turn_final 定界 / 提前回报被拒 /
旧世代忽略 / interrupt 复位）负责；这里只证明「搬走的是同一批函数对象」。
"""
import asyncio
import inspect

import numpy as np

from session.bff import Session
from session.core.playback import PlaybackMixin


def test_playback_methods_importable_and_signatures_match():
    want = {
        "notify_turn_final": (["self", "gen"], {}),
        "finish_turn_audio": (["self", "gen", "had_audio"], {}),
        "_playback_cap": (["self", "gen", "cap_s"], {"cap_s": None}),
        "finish_playback": (["self", "gen"], {}),
    }
    for name, (params, defaults) in want.items():
        fn = getattr(PlaybackMixin, name)
        sig = inspect.signature(fn)
        assert list(sig.parameters) == params
        assert {k: v.default for k, v in sig.parameters.items()
                if v.default is not inspect._empty} == defaults
        assert inspect.iscoroutinefunction(fn)


def test_session_inherits_playback_without_override():
    for name in ("notify_turn_final", "finish_turn_audio",
                 "_playback_cap", "finish_playback", "_init_playback"):
        assert getattr(Session, name) is getattr(PlaybackMixin, name)


def test_init_playback_sets_current_defaults():
    """状态仍挂实例：默认 pending=False / 无 timer / cap 取 services（缺省 3s）/ final_gen=None。"""
    from session.tests.test_outbound import make_session

    sess = make_session()
    assert sess.playback_pending is False
    assert sess._playback_timer is None
    assert sess.playback_cap_s == 3.0             # Svc 未配 playback_cap_s → 兜底 3s
    assert sess.final_gen is None


def test_turn_import_still_works_after_playback_move():
    from session.core.turn import TurnRunner

    assert callable(TurnRunner)


# ------------------------------------- S2 第二笔：修行为（只这三条，不扩大范围）
async def test_rearm_cancels_previous_cap_timer():
    """bug a：连续两次 arm 只有最后那个会触发；旧 timer 必须被取消。

    未修时：旧 timer 到点先收尾（0.2s）→ 第二次 arm 形同虚设，这里会先失败在 t1.cancelled()。
    """
    from session.tests.test_session import make_session

    sess = make_session()                       # playback_cap_s = 0.2
    await sess.services.asr.warmup()
    sess.speaking = True
    sess.final_gen = sess.gen                  # 允许 cap 超时后真的收尾
    await sess.finish_turn_audio(sess.gen, had_audio=True)
    t1 = sess._playback_timer
    await asyncio.sleep(0.1)
    await sess.finish_turn_audio(sess.gen, had_audio=True)   # 第二次 arm
    await asyncio.sleep(0)                    # 让取消在事件循环里落定
    # _playback_cap 内部吞掉 CancelledError 后 return，所以任务是「done」而非「cancelled」
    assert t1.done()                          # 旧 timer 已结束（不会再触发）
    assert sess.playback_pending is True
    await asyncio.sleep(0.13)                 # t≈0.23：旧 timer 的 0.2 已过，新的还没到
    assert sess.playback_pending is True      # 旧 timer 不得提前收尾
    await asyncio.sleep(0.12)                 # t≈0.35：新的 cap（≈0.3）已触发
    assert sess.playback_pending is False
    assert sess._playback_timer is None


async def test_cap_includes_turn_audio_duration():
    """评审 Critical 1：cap 起点 = 音频下发完毕，必须再加本轮音频时长，否则长回答被掐断。"""
    from session.tests.test_session import make_session

    sess = make_session()                       # playback_cap_s = 0.2
    await sess.services.asr.warmup()
    sess.speaking = True
    sess.final_gen = sess.gen
    sess._turn_audio_s = 0.15                   # 本轮音频 0.15s
    await sess.finish_turn_audio(sess.gen, had_audio=True)
    await asyncio.sleep(0.25)                   # 已过裸 cap(0.2)，未过 0.2+0.15
    assert sess.playback_pending is True        # 改前：这里已被掐断
    await asyncio.sleep(0.2)                    # t≈0.45 > 0.35
    assert sess.playback_pending is False
    await sess.close()


async def test_playback_decision_logs_are_one_line_each(capsys):
    """留痕：arm / cancel / 触发 各一行，含 gen、pending、timer 状态。"""
    from session.tests.test_session import make_session

    sess = make_session()
    await sess.services.asr.warmup()
    sess.speaking = True
    sess.final_gen = sess.gen
    await sess.finish_turn_audio(sess.gen, had_audio=True)
    await sess.finish_playback(sess.gen)
    await asyncio.sleep(0.25)                  # 让被取消的 cap 落定，日志不乱序
    out = capsys.readouterr().out
    arm = [l for l in out.splitlines() if "playback arm" in l]
    cancel = [l for l in out.splitlines() if "playback cancel" in l]
    done = [l for l in out.splitlines() if "playback done accepted" in l]
    assert len(arm) == 1 and "gen=" in arm[0] and "pending=" in arm[0] and "timer=" in arm[0]
    assert len(cancel) == 1 and "reason=" in cancel[0]
    assert len(done) == 1 and "gen=" in done[0]
    for l in arm + cancel + done:
        assert "\n" not in l


async def test_barge_hits_consumed_at_sentence_end():
    """bug b（只钉现状）：`barge.hits` 在收句时被消费即清零，生命周期 = 一句话。"""
    from session.tests.test_outbound import make_session

    sess = make_session()
    sess.speaking = True
    sess.barge.hits = ["打断"]
    await sess._on_vad_end(np.zeros(100, dtype=np.int16))   # 短于 min_audio → 不跑 ASR
    assert sess.barge.hits == []


async def test_playback_done_requires_int_gen():
    """P2-1：playback_done 的 gen 必须是非 bool 的 int，否则拒收（fail-closed）。"""
    from session.tests.test_session import make_session

    sess = make_session()
    sess.speaking = True
    sess.final_gen = sess.gen
    await sess.finish_turn_audio(sess.gen, had_audio=True)
    for bad in (None, "0", True):
        await sess.on_ctl({"type": "output.playback_done", "gen": bad})
        assert sess.playback_pending is True, f"gen={bad!r} 不应被接受"
    await sess.on_ctl({"type": "output.playback_done", "gen": sess.gen})
    assert sess.playback_pending is False
    await sess.close()


async def test_cap_expiry_delivers_listening_frame():
    """P1-4：cap 定时器**自然到期**（非手工 finish_playback）必须把 listening 帧发出去。

    改前：cap 到期 → finish_playback → _cancel_playback_timer 取消当前任务自己 →
    后续 send_state 的 await 被 CancelledError 打断，客户端收不到 listening（红）。
    """
    from session.tests.test_session import FakeWS, make_session

    class AwaitingWS(FakeWS):
        """真实 ws 在 send 处会挂起；这里显式让出一次，才会命中 cap 自取消的病灶。"""

        async def send_str(self, s):
            await asyncio.sleep(0)
            await super().send_str(s)

    sess = make_session()                       # playback_cap_s = 0.2
    sess.ws = AwaitingWS()
    await sess.services.asr.warmup()
    sess.speaking = True
    sess.final_gen = sess.gen
    await sess.finish_turn_audio(sess.gen, had_audio=True)
    # 2026-11-05：不再用「睡 cap+0.1s 再立刻断言」——那是墙钟余量，不是同步点。
    # 全量跑时进程被 OS 抢占/GC 停顿 ≥0.1s，cap 到期(0.2s)与这里(0.3s)两个 timer 会在
    # 同一次 _run_once 里一起到期；cap 协程在 send_str 的 `await asyncio.sleep(0)` 处让出后，
    # 断言会抢先执行，看到 states=[]（状态标志其实都已正确）→ 偶发假红。
    # 改成等「cap 任务真正结束」：任务返回时 send_str 必定已经返回，帧必定已入 events。
    cap = sess._playback_timer
    assert cap is not None, "arm 之后必须存在 cap 定时器"
    done, _ = await asyncio.wait({cap}, timeout=2)   # timeout 只是防挂死的保护，不是等待
    assert done, "cap 定时器 2s 内没有结束（兜底链失效）"
    assert not cap.cancelled(), "cap 到期后不该取消自身（取消会吞掉 listening 帧）"
    assert sess.playback_pending is False
    assert sess.speaking is False
    assert sess._playback_timer is None
    states = [e for e in sess.ws.events if e["type"] == "session.state"]
    assert states and states[-1]["v"] == "listening"
    await sess.close()


async def test_barge_hits_cleared_on_reset():
    """bug b：`reset` 必须清 `barge.hits`，否则上一句命中的关键词会剥到下一句。"""
    from session.tests.test_session import make_session

    sess = make_session()
    sess.barge.hits = ["打断"]
    await sess.on_ctl({"type": "session.reset"})
    assert sess.barge.hits == []


async def test_barge_hits_deduped_and_keyword_stripped_once():
    """P2-5：partial 累积重复命中只入列一次；剥关键词只剥「开头命令词」。"""
    from session.tests.test_session import make_session

    sess = make_session()
    sess.barge.keywords = ["打断"]
    await sess._barge_from_text("打断")
    await sess._barge_from_text("打断")          # partial 累积重复命中
    assert sess.barge.hits == ["打断"]          # 改前：["打断", "打断"]

    strip = sess._strip_keywords
    assert strip("打断，帮我讲个笑话", ["打断"]) == "帮我讲个笑话"
    # 2026-11-14 起命令词只认开头：句中同词不是命中，剥它会吞用户内容
    assert strip("帮我讲个笑话，打断", ["打断"]) == "帮我讲个笑话，打断"


async def test_barge_hits_cleared_at_new_turn_start():
    """清零时机 = 每轮开始：上一句收句前的残留不得参与下一句的关键词剥离。"""
    from session.tests.test_session import PCM, make_session

    sess = make_session()
    sess.barge.hits = ["打断"]
    await sess.start_turn(PCM)
    assert sess.barge.hits == []
    await sess.turn


async def test_history_passed_to_llm_is_snapshot():
    """bug c：LLM 读到的是快照副本，不是 Session 的 list 本体。"""
    from session.tests.test_session import PCM, make_session

    sess = make_session()
    await sess.services.asr.warmup()
    await sess.start_turn(PCM)
    await asyncio.sleep(0.05)
    got = sess.services.llm.last_stream_turn[1]
    assert got is not sess.history            # 读侧拿到副本
    assert got == [{"role": "user", "content": "在呢"}]   # 起轮时只有本轮用户消息
    await sess.close()


async def test_history_snapshot_copies_elements():
    """P2-3：快照是元素级拷贝，原地改 history 里的 dict 不影响读侧。"""
    from session.tests.test_session import PCM, make_session

    sess = make_session(llm_reply="这是一段很长的回复。" * 10, llm_delay=0.02)
    await sess.services.asr.warmup()
    await sess.start_turn(PCM)
    await asyncio.sleep(0.05)
    got = sess.services.llm.last_stream_turn[1]
    sess.history[0]["content"] = "被并发改写"
    assert got[0]["content"] == "在呢"
    await sess.close()


async def test_history_snapshot_isolated_from_concurrent_writes():
    """并发写（append / trim）不得让 LLM 读侧看到「半条消息」或事后追加的条目。"""
    from session.tests.test_session import PCM, make_session

    sess = make_session(llm_reply="这是一段很长的回复。" * 10, llm_delay=0.02)
    await sess.services.asr.warmup()
    await sess.start_turn(PCM)
    await asyncio.sleep(0.05)
    got = sess.services.llm.last_stream_turn[1]
    snap = list(got)
    # 模拟另一条写入路径在流式期间改同一个结构
    sess.history.append({"role": "user", "content": "并发写"})
    sess.history.append({"role": "assistant", "content": "半条"})
    sess.trim_history()
    await sess.turn
    assert got == snap            # 快照不被并发写污染
    await sess.close()

