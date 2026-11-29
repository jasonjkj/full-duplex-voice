"""空闲挂断（IdleWatch）：长时间没有对话 → 先提醒，再结束通话。

判定口径（2026-11-08 主人拍板）：
 - **麦克风关着不计时**：切后台/手动关麦是合法通话态，只让麦不该被挂断。
   服务端拿不到显式开关麦状态，用「最近还有没有上行音频帧」推断
   （`MIC_OPEN_WINDOW_S` 内收到过帧 = 麦开着）。
 - 计时基准 = 最后一次**有意义活动**：用户起句/收句、打字、轮次状态迁移。
 - 在途轮次 / 出声期 / 等 `playback_done` 不算空闲：正在说话的人不会被掐。
 - **到期提醒**（2026-11-08 追加）：到点前几档让知秋先说一句（脚本台词，不走 LLM、
   不进历史）；提醒**不刷新空闲基准**，否则自己把自己叫醒、永远挂不断。
 - 到点：先说一句告别，再发 `error{fatal:true, code:"idle_timeout"}` 并正常关闭连接。
   两端客户端都把 fatal 当终止（不再自动重连），所以不会「断了重连、重连再断」空转。

`idle_close_minutes: 0`（缺省）= 完全关闭；`idle_remind_minutes_before` 为空 = 不提醒。
"""
from __future__ import annotations

import asyncio
import contextlib
import time

from . import state as st
from .log import _log

# 巡检间隔：够粗（不占 CPU），相对「分钟」级阈值误差可忽略
IDLE_TICK_S = 5.0
# 麦开着判据：这么久没收到任何上行音频帧 = 视为麦克风已关（20ms 一帧，正常不会断流）
MIC_OPEN_WINDOW_S = 3.0
# 提醒台词（按「距到点还剩多少秒」取；不在表里的档位走通用文案）
_IDLE_REMIND_LINES = {
    300: "好像安静好一会儿了，我先在这儿等着。",
    120: "还没听到你的声音，我有点困了。",
    60: "再不说话，我可就先去休息啦。",
}
HANGUP_LINE = "那我先去休息了，想我了再叫我。"
# 告别/提醒最多等多久客户端播完（不拿 playback_cap 全额 30s 堵住收尾）
_SPEAK_WAIT_S = 10.0


class IdleMixin:
    def _init_idle(self):
        self.idle_close_s = float(getattr(self.services, "idle_close_minutes", 0) or 0) * 60.0
        remind = getattr(self.services, "idle_remind_s", None) or []
        self._idle_remind_s = sorted({float(x) for x in remind}, reverse=True)
        self._idle_reminded: set[float] = set()
        self._idle_reminding = False      # 提醒台词期间：状态帧/出声都不算「活动」
        self._last_activity = time.monotonic()
        self._last_audio = 0.0          # 0 = 本次连接还没收到过音频帧
        self._idle_task: asyncio.Task | None = None

    # ---------------------------------------------------------------- 基准刷新
    def _touch_activity(self, *, force: bool = False):
        """一次有意义活动：把空闲基准推到当前时刻（提醒台词自身不算）。

        `force=True`：真人发起的一轮（`_arm_turn`）。提醒台词期间也要记账 ——
        否则用户在提醒里说完一轮、台词播完的下一 tick 就被判超时直接告别。
        """
        if self._idle_reminding and not force:
            return
        self._last_activity = time.monotonic()
        self._idle_reminded.clear()

    def _note_audio(self):
        """收到上行音频帧：既是「麦开着」的证据，也在重新开麦时重起算。"""
        now = time.monotonic()
        if now - self._last_audio > MIC_OPEN_WINDOW_S:
            # 麦刚从关到开（或重连后第一帧）：别拿旧的静默时长立刻判死，提醒档位也重算
            self._last_activity = now
            self._idle_reminded.clear()
        self._last_audio = now

    # ---------------------------------------------------------------- 巡检
    def _idle_active(self, now: float) -> bool:
        """此刻是否在「计时」：麦开着、无在途轮次、不在提醒台词里。"""
        if self.idle_close_s <= 0:
            return False
        if now - self._last_audio > MIC_OPEN_WINDOW_S:
            return False
        if self._turn_active() or self.speaking or self.playback_pending:
            return False
        return not self._idle_reminding

    def _idle_expired(self, now: float) -> bool:
        """到点判定（纯函数，单测直接喂时间）。"""
        if not self._idle_active(now):
            return False
        return now - self._last_activity >= self.idle_close_s

    def _idle_due_reminders(self, now: float) -> list[float]:
        """该说一句提醒的档位：返回最紧急的一档（跳过的一律记账，避免补说一串）。"""
        if not self._idle_active(now) or not self._idle_remind_s:
            return []
        remaining = self.idle_close_s - (now - self._last_activity)
        due = [t for t in self._idle_remind_s
               if remaining <= t and t not in self._idle_reminded]
        if not due:
            return []
        self._idle_reminded.update(due)
        return [due[-1]]      # 已按大到小排：最后一档 = 剩余最少 = 最紧急

    def _start_idle_watch(self) -> None:
        if self.idle_close_s <= 0 or self._idle_task is not None:
            return
        self._idle_task = asyncio.create_task(self._idle_loop())

    def _stop_idle(self) -> None:
        task, self._idle_task = self._idle_task, None
        if task is not None and task is not asyncio.current_task():
            task.cancel()

    async def _idle_loop(self) -> None:
        while True:
            await asyncio.sleep(IDLE_TICK_S)
            now = time.monotonic()
            for left in self._idle_due_reminders(now):
                # 「它怎么自己开口了」的唯一解释来源：提醒台词不走 LLM，别被当成模型乱说
                _log(f"[session] idle 提醒 剩余={int(left)}s id={self.id}")
                await self._idle_speak(_remind_line(left))
            if self._idle_reminding:
                continue
            if self._turn_active() or self.speaking or self.playback_pending:
                self._last_activity = now   # 在途轮次持续刷新，不抢正在说话的人
                continue
            if not self._idle_expired(now):
                continue
            await self._idle_hangup()
            return

    async def _idle_speak(self, text: str) -> None:
        """让知秋说一句脚本台词：不走 LLM、不进历史、**不刷新空闲基准**。"""
        s = self
        gen = s.gen
        utt = s.next_utt()
        svc = s.services
        had_audio = False
        # 脚本台词不走 _arm_turn，必须自己清「本轮音频时长」：否则 cap 会混入上一轮，
        # 旧客户端不回报时 speaking 多挂几秒（第二轮评审 Minor）。
        s._turn_audio_s = 0.0
        self._idle_reminding = True
        try:
            await s.send_state(st.SPEAKING, utt=utt)

            async def _one():
                yield 0, text

            async with contextlib.aclosing(
                    svc.tts_stream(s.tts, _one(), svc.tts_lookahead)) as tts_gen:
                async for i, data, last, mime in tts_gen:
                    if gen != s.gen:
                        return
                    if data is None:
                        continue
                    if not had_audio:
                        had_audio = True
                        await s.send_json({"type": "response.audio.sentence", "gen": gen, "i": i,
                                           "text": text})
                    s.seq += 1
                    await s.send_audio(gen, i, data, last=last, mime=mime)
            if gen != s.gen:
                return
            await s.send_json({"type": "response.text.done", "text": text, "gen": gen, "seq": s.seq,
                               "utt": utt, "display_text": text})
            await s.finish_turn_audio(gen, had_audio=had_audio)
            if had_audio:
                await s.notify_turn_final(gen)
                # 等客户端真正播完再收尾（超时就不等了，别堵住挂断）。
                # 等待窗要覆盖「兜底 cap + 本轮音频时长」，否则告别语比 cap 长时先关 ws、
                # playback_done 落空（cap 3s 后这条从「最多等 10s」退化成 3s，第二轮评审 Minor）。
                deadline = time.monotonic() + min(
                    s.playback_cap_s + s._turn_audio_s, _SPEAK_WAIT_S)
                while (s.playback_pending and gen == s.gen
                       and time.monotonic() < deadline):
                    await asyncio.sleep(0.05)
        finally:
            self._idle_reminding = False

    async def _idle_hangup(self) -> None:
        self._idle_task = None
        _log(f"[session] idle 挂断：静默 {int(self.idle_close_s)}s（麦开着、无对话） id={self.id}")
        try:
            await self._idle_speak(HANGUP_LINE)
        except Exception as e:      # 告别台词失败不影响挂断
            _log(f"[session] idle 告别台词失败: {type(e).__name__}: {e}")
        try:
            await self.send_json({
                "type": "error", "code": "idle_timeout", "fatal": True,
                "text": "长时间没有对话，通话已结束。",
            })
        except Exception as e:      # 对端已断：发不出去不影响收尾
            _log(f"[session] idle 挂断提示发送失败: {type(e).__name__}: {e}")
        try:
            await self.ws.close(code=1000, message=b"idle")
        except Exception as e:
            _log(f"[session] idle 挂断关闭连接失败: {type(e).__name__}: {e}")


def _remind_line(left_s: float) -> str:
    line = _IDLE_REMIND_LINES.get(left_s)
    if line:
        return line
    minutes = max(1, int(round(left_s / 60)))
    return f"还有 {minutes} 分钟没听到你说话，我就先去休息了。"

