package com.zhiqiu.voice.domain.call

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 通话展示判定测试（纯函数）：把「界面该摆什么」的四种现场钉住——
 * 离线点通话键、挂断后服务端仍推 speaking、被别的 App 占麦、息屏保留通话。
 */
class CallRulesTest {

    @Test
    fun `离线时点通话键只提示，不发接通`() {
        assertEquals(MicTap.OFFLINE, micTap(connected = false, micOn = false))
        // 离线但界面还认为在通话（服务刚断开）：同样只提示，不下发挂断
        assertEquals(MicTap.OFFLINE, micTap(connected = false, micOn = true))
    }

    @Test
    fun `在线时未通话为接通、通话中为挂断`() {
        assertEquals(MicTap.CALL, micTap(connected = true, micOn = false))
        assertEquals(MicTap.HANGUP, micTap(connected = true, micOn = true))
    }

    @Test
    fun `打断键在出声与思考时可见`() {
        assertTrue(bargeVisible(connected = true, micOn = true, busyOwner = "self", lastState = "speaking"))
        // 思考期没有音频可停，但在途回答可以被取消（2026-11-12 主人实测要求）
        assertTrue(bargeVisible(connected = true, micOn = true, busyOwner = "self", lastState = "thinking"))
        // 挂断后服务端在途推 speaking：不许再摆打断
        assertFalse(bargeVisible(connected = true, micOn = false, busyOwner = "none", lastState = "speaking"))
        // 被别的 App 占麦（暂停中）
        assertFalse(bargeVisible(connected = true, micOn = true, busyOwner = "other", lastState = "speaking"))
        assertFalse(bargeVisible(connected = false, micOn = true, busyOwner = "self", lastState = "speaking"))
        // 空闲/聆听期没有在途轮可取消
        assertFalse(bargeVisible(connected = true, micOn = true, busyOwner = "self", lastState = "listening"))
    }

    @Test
    fun `涟漪只跟出声与占用走`() {
        assertTrue(rippleActive(micOn = true, busyOwner = "self", lastState = "speaking"))
        assertFalse(rippleActive(micOn = false, busyOwner = "self", lastState = "speaking"))
        assertFalse(rippleActive(micOn = true, busyOwner = "other", lastState = "speaking"))
        assertFalse(rippleActive(micOn = true, busyOwner = "self", lastState = "listening"))
    }

    @Test
    fun `后台继续通话的三个前提缺一不可`() {
        // 开关开着：切到别的 App（屏幕亮）与锁屏同样保留麦克风，不再看屏幕状态
        assertTrue(
            keepsMicInBackground(micOn = true, backgroundCall = true, pageAllowsMic = true)
        )
        // 没接通 / 开关没开 / 当前页不许占麦
        assertFalse(
            keepsMicInBackground(micOn = false, backgroundCall = true, pageAllowsMic = true)
        )
        assertFalse(
            keepsMicInBackground(micOn = true, backgroundCall = false, pageAllowsMic = true)
        )
        assertFalse(
            keepsMicInBackground(micOn = true, backgroundCall = true, pageAllowsMic = false)
        )
    }

    @Test
    fun `通话中常亮四个条件缺一不可`() {
        assertTrue(
            keepsScreenOn(micOn = true, onChatPage = true, foreground = true, prefOn = true)
        )
        // 没接通 / 不在对话页（设置页允许占麦但不算）/ 退到后台 / 开关关掉
        assertFalse(
            keepsScreenOn(micOn = false, onChatPage = true, foreground = true, prefOn = true)
        )
        assertFalse(
            keepsScreenOn(micOn = true, onChatPage = false, foreground = true, prefOn = true)
        )
        assertFalse(
            keepsScreenOn(micOn = true, onChatPage = true, foreground = false, prefOn = true)
        )
        assertFalse(
            keepsScreenOn(micOn = true, onChatPage = true, foreground = true, prefOn = false)
        )
    }

    @Test
    fun `熄屏保留麦只看熄屏开关且必须已接通`() {
        // 熄屏（用户按电源键）与「切走别的 App」是两条独立语义
        assertTrue(
            keepsMicOnScreenOff(micOn = true, screenOffCall = true, pageAllowsMic = true)
        )
        assertFalse(
            keepsMicOnScreenOff(micOn = false, screenOffCall = true, pageAllowsMic = true)
        )
        assertFalse(
            keepsMicOnScreenOff(micOn = true, screenOffCall = false, pageAllowsMic = true)
        )
        assertFalse(
            keepsMicOnScreenOff(micOn = true, screenOffCall = true, pageAllowsMic = false)
        )
    }

    @Test
    fun `恢复入口只在被别的应用占用且在线时给出`() {
        assertTrue(canRestoreMic(connected = true, busyOwner = "other"))
        assertFalse(canRestoreMic(connected = true, busyOwner = "self"))
        assertFalse(canRestoreMic(connected = true, busyOwner = "none"))
        assertFalse(canRestoreMic(connected = false, busyOwner = "other"))
    }

    @Test
    fun `挂断后麦克风意图清零`() {
        // 用户挂断与引擎自挂断共用同一条裁决：任何一侧漏清，快照都会把麦还原
        assertFalse(micIntentAfterHangup())
    }
}
