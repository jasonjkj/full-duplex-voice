"""出声期（PlaybackGate）：整轮音频下发完毕后的「客户端还没播完」窗口。

S2 搬家（2026-11-04）：`notify_turn_final` / `finish_turn_audio` / `_playback_cap` /
`finish_playback` 从 `session.py` **逐字搬出**（零语义变化），`Session` 通过继承复用同一批
函数对象（`Session.finish_playback is PlaybackMixin.finish_playback`），调用点（含 `turn.py`）不变。

状态（`playback_pending` / `_playback_timer` / `playback_cap_s` / `final_gen`）仍挂在 Session 实例上，
由 `_init_playback()` 统一初始化：`interrupt` / `close` / `start_turn` 也直接读写它们
（与 S1 的 `seq` 同理，不属于本模块独占）。

纪律：本模块只定界「出声期何时结束」，不含取词/打断判定；任何行为改动必须另开一笔提交并附回归用例。
"""
from __future__ import annotations

import asyncio

from . import state as st
from .log import _log  # 日志入口走同域叶子：不从 turn 取，避免被间接拖进 asr 域


class PlaybackMixin:
    # 播放状态机（2026-11-14）：PLAYING → HOLD → PLAYING / CUT。
    # 状态只用于「同一条下行帧不发两遍」与「resume 只在 HOLD 有效」，不搬任何播放数据。
    PB_PLAYING = "playing"
    PB_HOLD = "hold"
    PB_CUT = "cut"

    def _init_playback(self):
        # 播放期跟踪：音频下发完 ≠ 浏览器播完（客户端回报 playback_done 才收尾）
        self.playback_pending = False
        self._playback_timer: asyncio.Task | None = None
        self.playback_cap_s = getattr(self.services, "playback_cap_s", 3.0)
        # 权威出声期定界（P1 根治，2026-11-02）：服务端在**整轮**音频流下发完毕后
        # 发一个 `turn_final`（带当前 gen）。客户端只有「收到 turn_final 且队列排空」
        # 才回报 playback_done —— 否则 lookahead 下的句间空档会被客户端当成「播完」，
        # 提前打断还在合成剩余句的在途 turn，丢句。
        # final_gen = 已经发过 turn_final 的世代；None = 本轮还没到收尾。
        self.final_gen: int | None = None
        # 播放状态机：session 不再直接发 pause / resume / interrupt 三帧，一律走下面三个方法。
        self._pb_state = self.PB_PLAYING

    # ---------------------------------------------------------------- 播放状态机
    async def hold(self, reason: str) -> bool:
        """冻住客户端播放（保留缓冲），重复调用幂等。"""
        if self._pb_state == self.PB_HOLD:
            return True
        self._pb_state = self.PB_HOLD
        await self.send_json({"type": "response.audio.pause", "gen": self.gen,
                              "seq": self.seq})
        _log(f"[session] audio hold gen={self.gen} reason={reason}")
        return True

    async def resume(self, reason: str) -> bool:
        """从断点续播：只有 HOLD 态有效（其它态不发帧）。"""
        if self._pb_state != self.PB_HOLD:
            _log(f"[session] audio resume 忽略 gen={self.gen} "
                 f"state={self._pb_state} reason={reason}")
            return False
        self._pb_state = self.PB_PLAYING
        await self.send_json({"type": "response.audio.resume", "gen": self.gen,
                              "seq": self.seq})
        _log(f"[session] audio resume gen={self.gen} reason={reason}")
        # 暂停时撤掉了兜底 timer：已收尾且有音频在播就重新 arm（只会晚触发，不会提前收尾）
        if self.playback_pending and self.final_gen == self.gen and not self._playback_timer:
            self._arm_playback_cap(self.gen)
        return True

    async def confirm_cut(self, reason: str, *, retain_ms: int = 0) -> None:
        """确认打断：发 interrupt 帧。`retain_ms>0` = 客户端保留未播队列（误打断续播用）。"""
        self._pb_state = self.PB_HOLD if retain_ms > 0 else self.PB_CUT
        await self.send_json({"type": "response.interrupt", "gen": self.gen,
                              "seq": self.seq, "source": reason,
                              "retain_ms": retain_ms})
        _log(f"[session] audio cut gen={self.gen} retain_ms={retain_ms} "
             f"state={self._pb_state} reason={reason}")

    # ---------------------------------------------------------------- 打断仲裁
    def _cancel_playback_timer(self, reason: str) -> bool:
        """取消兜底定时器（每次决策只打一行结构化日志）。返回是否真的取消了 timer。"""
        if not self._playback_timer:
            return False
        if self._playback_timer is asyncio.current_task():
            # cap 自然到期时，finish_playback 会走到这里“取消自己”：若真 cancel，
            # 后续 send_state 的 await 会被 CancelledError 打断，客户端收不到 listening 帧。
            self._playback_timer = None
            _log(f"[session] playback timer self-expired gen={self.gen} "
                 f"pending={self.playback_pending} timer=cleared reason={reason}")
            return False
        self._playback_timer.cancel()
        self._playback_timer = None
        _log(f"[session] playback cancel gen={self.gen} pending={self.playback_pending} "
             f"timer=cleared reason={reason}")
        return True

    async def notify_turn_final(self, gen: int) -> None:
        """整轮音频流下发完毕 → 发 `turn_final` 权威定界帧，并记下 final_gen。

        必须在 `finish_turn_audio` 之后调用（turn.py 里 tts 流循环结束后）：
        先把 `playback_pending=True` 置好，再发 turn_final，客户端零延迟回报才不会被拒。
        客户端据此知道「不会再来了」，才允许在队列排空时回报 playback_done。
        """
        if gen != self.gen:
            return
        self.final_gen = gen
        await self.send_json({"type": "response.audio.done", "gen": gen, "seq": self.seq})

    async def finish_turn_audio(self, gen: int, had_audio: bool):
        """一轮音频下发完毕：有音频则保持出声期，等客户端 playback_done 再收尾。

        2026-11-02：收尾前先由 turn.py 调 `finish_turn_audio` 置 pending，再发权威定界帧
        `notify_turn_final`；`finish_playback` 只有在 final_gen 已到当前世代时才接受回报 ——
        否则 lookahead 句间空档的提前 playback_done 会被误接受，打断在途 turn。
        """
        if gen != self.gen:
            return
        if not had_audio:
            self.speaking = False
            self.final_gen = None
            # 新轮没产出音频：上一轮的 HOLD/CUT 不应残留（否则下一次 pause 窗会对着
            # 一个「没被冻住」的客户端发 resume 帧）。
            self._pb_state = self.PB_PLAYING
            await self.send_state(st.LISTENING)
            return
        # 新世代开始下发音频：客户端按硬约束丢弃上一世代的保留队列，播放态回到 PLAYING；
        # 误打断续播的 2s 定时器就此作废（已经有新内容了）。
        self._pb_state = self.PB_PLAYING
        cancel = getattr(self, "_cancel_resume_timer", None)
        if callable(cancel):
            cancel("audio")
        # 连续两次 arm 只留最后一个：旧 timer 不取消会提前把本轮收尾（P2 修复）。
        prev = self._cancel_playback_timer("re-arm")
        self.playback_pending = True
        self._arm_playback_cap(gen, prev=prev)

    def _arm_playback_cap(self, gen: int, *, prev: bool | None = None):
        """armed 兜底 timer。cap 起点 = 音频下发完毕 ≈ 开始播放，所以必须再加**本轮音频时长**：
        只等 3s 会把任何长于 3s 的回答从中间掐断（评审 Critical 1，2026-11-08）。

        二期-4：暂停时撤掉、恢复时重 arm（`prev=None` 表示这次不是 re-arm）。
        """
        cap_s = self.playback_cap_s + self._turn_audio_s
        self._playback_timer = asyncio.create_task(self._playback_cap(gen, cap_s))
        _log(f"[session] playback arm gen={gen} pending={self.playback_pending} "
             f"audio={self._turn_audio_s:.1f}s cap={cap_s:.1f}s "
             f"timer=armed prev={'cancelled' if prev else 'none'}")

    async def _playback_cap(self, gen: int, cap_s: float | None = None):
        """兜底：客户端不回报（旧前端/异常）也不能永远停在出声期。"""
        try:
            await asyncio.sleep(self.playback_cap_s if cap_s is None else cap_s)
        except asyncio.CancelledError:
            return
        if self.playback_pending:
            _log(f"[session] playback timeout gen={gen} pending={self.playback_pending} "
                 f"timer=firing → 强制 finish_playback")
            await self.finish_playback(gen)
        else:
            self._playback_timer = None   # 已被 playback_done 收尾：清掉自己的引用

    async def finish_playback(self, gen: int | None):
        if not self.playback_pending:
            return
        if self.paused:
            # 暂停中客户端不会真的排空（声音冻在断点）：这时的 done 只可能是旧回报。
            _log(f"[session] playback_done 被拒：暂停中 gen={gen}（等 resume 后再收尾）")
            return
        if gen is not None and gen != self.gen:
            return  # 旧世代的播放回报，忽略
        # 权威定界：还没发过本轮 turn_final（= 整轮音频仍在合成/下发中）就不该收尾，
        # 否则 lookahead 句间空档的提前回报会被误接受 → 丢句（P1 根治）。
        if self.final_gen != self.gen:
            _log(f"[session] playback_done 被拒：turn_final 未达 gen={self.gen} "
                 f"(final_gen={self.final_gen}) pending={self.playback_pending} "
                 f"timer={'armed' if self._playback_timer else 'none'}，仍在合成中")
            return
        self.playback_pending = False
        had_timer = self._cancel_playback_timer("done")
        self.speaking = False
        self._pb_state = self.PB_PLAYING
        _log(f"[session] playback done accepted gen={gen} pending=False "
             f"timer={'cleared' if had_timer else 'none'}")
        await self.send_state(st.LISTENING)
