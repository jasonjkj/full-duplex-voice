package com.zhiqiu.voice.shared.status

import com.zhiqiu.voice.R

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 纯状态归约器测试（不依赖真机/View）。
 *
 * 每个状态断言的是**一整套指令**：文案资源 id + 可见性（布尔）+ 灯色/色调。
 * 这样 Activity / Service 的 apply 侧只剩「照着指令设控件」，判断不再散落在两处。
 */
class UiReduceTest {

    private fun conn(
        phase: ConnPhase = ConnPhase.OFFLINE,
        attempt: Int = 0,
        mic: Boolean = false,
        owner: String = "none",
        last: String = "idle",
        micAllowed: Boolean = true,
    ): List<UiCommand> = reduceConn(ConnState(phase, attempt), mic, owner, last, micAllowed)

    private fun title(cmds: List<UiCommand>) = cmds.cmd<UiCommand.Title>()!!
    private fun card(cmds: List<UiCommand>) = cmds.cmd<UiCommand.ConnCard>()!!
    private fun status(cmds: List<UiCommand>) = cmds.cmd<UiCommand.Status>()
    private fun notifBody(cmds: List<UiCommand>) = cmds.cmd<UiCommand.NotifBody>()!!
    private fun cue(cmds: List<UiCommand>) = cmds.cmd<UiCommand.Cue>()?.cue
    private fun thinking(onChatPage: Boolean = true, mic: Boolean = true, owner: String = "self",
                         last: String = "thinking") =
        reduceCall(mic, owner, last, onChatPage).cmd<UiCommand.ThinkingBar>()!!.on
    private fun micStrip(onChatPage: Boolean = true, mic: Boolean = true, owner: String = "none",
                         last: String = "idle") =
        reduceCall(mic, owner, last, onChatPage).cmd<UiCommand.MicStrip>()!!

    // ------------------------------------------------------------ 连接状态
    @Test
    fun `离线：红点压暗、未连接文案、通知报未连接`() {
        val c = conn()
        assertEquals(R.string.title_chat, title(c).label)
        assertEquals(R.color.state_err, title(c).dotColorRes)
        assertTrue(title(c).dimmed)
        assertEquals(R.string.set_conn_off, card(c).text)
        assertEquals(R.color.state_err, card(c).dotColorRes)
        assertEquals(ConnTone.BODY, card(c).tone)
        assertEquals(R.string.conn_off, status(c)?.text)
        assertNull(status(c)?.arg)
        assertEquals(R.string.notify_state_offline, c.cmd<UiCommand.NotifState>()?.text)
        assertEquals(R.string.notify_text_offline, notifBody(c).text)
        assertNull(notifBody(c).arg)
        assertEquals(A11yCue.OFFLINE, cue(c))
    }

    @Test
    fun `连接中：黄点压暗、连接中文案、通知报连接中`() {
        val c = conn(ConnPhase.CONNECTING)
        assertEquals(R.color.dot_transcribing, title(c).dotColorRes)
        assertTrue(title(c).dimmed)
        assertEquals(R.string.set_conn_ing, card(c).text)
        assertEquals(ConnTone.VARIANT, card(c).tone)
        assertEquals(R.string.conn_ing, status(c)?.text)
        assertEquals(R.string.notify_state_connecting, c.cmd<UiCommand.NotifState>()?.text)
        assertEquals(R.string.notify_text_connecting, notifBody(c).text)
        assertEquals(A11yCue.CONNECTING, cue(c))
    }

    @Test
    fun `连接中重连第N次：状态条与通知正文都带次数`() {
        val c = conn(ConnPhase.CONNECTING, attempt = 3)
        assertEquals(R.string.conn_retry, status(c)?.text)
        assertEquals(3, status(c)?.arg ?: -1)
        assertEquals(R.string.notify_state_connecting, c.cmd<UiCommand.NotifState>()?.text)
        assertEquals(R.string.notify_text_retry, notifBody(c).text)
        assertEquals(3, notifBody(c).arg ?: -1)
        assertEquals(A11yCue.CONNECTING, cue(c))
    }

    @Test
    fun `在线待机：绿灯不压暗、待机文案、通知报待机`() {
        val c = conn(ConnPhase.ONLINE)
        assertEquals(R.string.title_chat, title(c).label)
        assertEquals(R.color.state_ok, title(c).dotColorRes)
        assertFalse(title(c).dimmed)
        assertEquals(R.string.set_conn_ok, card(c).text)
        assertEquals(ConnTone.ACCENT, card(c).tone)
        assertEquals(R.color.state_ok, card(c).dotColorRes)
        assertEquals(R.string.state_idle, status(c)?.text)
        assertEquals(R.string.notify_state_idle, c.cmd<UiCommand.NotifState>()?.text)
        assertEquals(R.string.notify_text_idle, notifBody(c).text)
        assertEquals(A11yCue.NONE, cue(c))
    }

    // ------------------------------------------------------------ 通话轮次
    @Test
    fun `聆听：标题不再带通话后缀、轮次文案、读屏播聆听`() {
        val c = conn(ConnPhase.ONLINE, mic = true, owner = "self", last = "listening")
        // 通话态改由右上角挂断键表达：标题恒为「知秋」，不再拼「· 通话中」（2026-11-08）
        assertEquals(R.string.title_chat, title(c).label)
        assertNull(status(c))
        assertEquals(UiCommand.StatusTurn, c.cmd<UiCommand.StatusTurn>())
        assertEquals(R.string.state_listening, c.cmd<UiCommand.NotifState>()?.text)
        assertEquals(R.string.notify_text, notifBody(c).text)
        assertEquals(A11yCue.LISTENING, cue(c))
        assertFalse(thinking(last = "listening"))
    }

    @Test
    fun `思考：轮次文案、扫光条开、通知报思考`() {
        val c = conn(ConnPhase.ONLINE, mic = true, owner = "self", last = "thinking")
        assertNull(status(c))
        assertEquals(R.string.state_thinking, c.cmd<UiCommand.NotifState>()?.text)
        assertEquals(A11yCue.NONE, cue(c))
        assertTrue(thinking())
    }

    @Test
    fun `说话：轮次文案、扫光条关、读屏播说话`() {
        val c = conn(ConnPhase.ONLINE, mic = true, owner = "self", last = "speaking")
        assertEquals(R.string.state_speaking, c.cmd<UiCommand.NotifState>()?.text)
        assertEquals(A11yCue.SPEAKING, cue(c))
        assertFalse(thinking(last = "speaking"))
    }

    @Test
    fun `暂停：报暂停不报轮次，通知报被占用`() {
        val c = conn(ConnPhase.ONLINE, mic = true, owner = "other", last = "speaking")
        assertEquals(R.string.state_paused, status(c)?.text)
        assertEquals(R.string.notify_state_occupied, c.cmd<UiCommand.NotifState>()?.text)
        assertEquals(R.string.notify_text_occupied, notifBody(c).text)
        assertEquals(A11yCue.PAUSED, cue(c))
        assertFalse(thinking(owner = "other", last = "thinking"))
    }

    @Test
    fun `挂断：服务端残留聆听也按待机，不冒充通话`() {
        val c = conn(ConnPhase.ONLINE, mic = false, owner = "none", last = "listening")
        assertEquals(R.string.state_idle, status(c)?.text)
        assertEquals(R.string.notify_state_idle, c.cmd<UiCommand.NotifState>()?.text)
        assertEquals(R.string.notify_text_idle, notifBody(c).text)
        assertEquals(A11yCue.NONE, cue(c))
        assertEquals(MicTone.NONE, micStrip(mic = false).dotTone)
        assertFalse(thinking(mic = false, last = "thinking"))
    }

    @Test
    fun `让出话筒：报已暂停，通知与主界面同一类语义`() {
        val c = conn(ConnPhase.ONLINE, mic = true, owner = "none", micAllowed = false)
        assertEquals(R.string.state_suspended, status(c)?.text)
        assertEquals(R.string.notify_state_paused, c.cmd<UiCommand.NotifState>()?.text)
        assertEquals(R.string.notify_text_paused, notifBody(c).text)
        assertEquals(A11yCue.PAUSED, cue(c))
    }

    // ------------------------------------------------------------ 麦克风面板
    @Test
    fun `麦克风被占用：红点、占用文案、可点恢复、思考条收起`() {
        val strip = micStrip(owner = "other", last = "thinking")
        assertEquals(MicTone.OTHER, strip.dotTone)
        assertEquals(R.string.busy_other, strip.chatText)
        assertEquals(R.string.set_busy_other, strip.settingsText)
        assertTrue(strip.holdVisible)
        assertTrue(strip.clickable)
        assertEquals(R.string.a11y_busy_restore, strip.a11yText)
        assertFalse(thinking(owner = "other", last = "thinking"))
    }

    @Test
    fun `占用提示只在对话页可见，离开对话页仍可点恢复`() {
        val strip = micStrip(onChatPage = false, owner = "other")
        assertFalse(strip.holdVisible)
        assertTrue(strip.clickable)
    }

    @Test
    fun `麦克风自用：绿点、使用中文案、不可点`() {
        val strip = micStrip(owner = "self", last = "speaking")
        assertEquals(MicTone.SELF, strip.dotTone)
        assertEquals(R.string.busy_self, strip.chatText)
        assertEquals(R.string.set_busy_self, strip.settingsText)
        assertFalse(strip.holdVisible)
        assertFalse(strip.clickable)
        assertEquals(R.string.a11y_busy, strip.a11yText)
    }

    @Test
    fun `麦克风关着：灰点走主题色、关闭文案`() {
        val strip = micStrip(owner = "none")
        assertEquals(MicTone.NONE, strip.dotTone)
        assertEquals(R.string.busy_none, strip.chatText)
        assertEquals(R.string.set_busy_none, strip.settingsText)
        assertFalse(strip.clickable)
    }

    // ------------------------------------------------------------ 指令集约束
    @Test
    fun `每种表面至多一条指令`() {
        val c = conn(ConnPhase.ONLINE, mic = true, owner = "self", last = "listening")
        assertEquals(1, c.count { it is UiCommand.Title })
        assertEquals(1, c.count { it is UiCommand.ConnCard })
        assertEquals(1, c.count { it is UiCommand.NotifState })
        assertEquals(1, c.count { it is UiCommand.NotifBody })
        assertEquals(1, c.count { it is UiCommand.Cue })
        // 状态条恰好是「固定文案」与「动态轮次」二选一
        assertEquals(1, c.count { it is UiCommand.Status || it is UiCommand.StatusTurn })
        val call = reduceCall(true, "self", "listening", onChatPage = true)
        assertEquals(1, call.count { it is UiCommand.MicStrip })
        assertEquals(1, call.count { it is UiCommand.ThinkingBar })
    }
}
