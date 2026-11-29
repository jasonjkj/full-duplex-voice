package com.zhiqiu.voice.domain.call

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 麦克风闸门判定测试（纯函数，不依赖真机）。
 *
 * 覆盖现场最容易撞的四种：切后台、回前台、来电抢占后恢复、页面离屏 + 焦点回来。
 */
class MicGateTest {

    private fun gate(
        uiAllows: Boolean = true,
        focusHeld: Boolean = true,
        busyOwner: String = "none",
        callOn: Boolean = true,
    ) = shouldMicOn(uiAllows, focusHeld, busyOwner, callOn)

    @Test
    fun `全部满足：on，原因通话中`() {
        val g = gate()
        assertTrue(g.on)
        assertEquals(MicGateResult.ON, g.result)
        assertEquals(MicGateReason.CALL_ON, g.reason)
    }

    @Test
    fun `用户没开通话：off，原因是没在通话`() {
        val g = gate(callOn = false)
        assertFalse(g.on)
        assertEquals(MicGateReason.NO_CALL, g.reason)
    }

    @Test
    fun `切后台或离屏：界面收回授权就 off，焦点在也不开`() {
        val g = gate(uiAllows = false)
        assertFalse(g.on)
        assertEquals(MicGateResult.OFF, g.result)
        assertEquals(MicGateReason.UI_OFF, g.reason)
    }

    @Test
    fun `页面离屏且焦点回来：仍 off，不许偷偷讲话筒打开`() {
        val g = gate(uiAllows = false, focusHeld = true, callOn = true)
        assertEquals(MicGateResult.OFF, g.result)
        assertEquals(MicGateReason.UI_OFF, g.reason)
    }

    @Test
    fun `焦点被抢：暂停，不是挂断`() {
        val g = gate(focusHeld = false, busyOwner = "other", callOn = true)
        assertFalse(g.on)
        assertEquals(MicGateResult.PAUSED, g.result)
        assertEquals(MicGateReason.OCCUPIED, g.reason)
    }

    @Test
    fun `焦点丢失但没标占用：暂停，原因是焦点丢失`() {
        val g = gate(focusHeld = false, busyOwner = "none")
        assertEquals(MicGateResult.PAUSED, g.result)
        assertEquals(MicGateReason.FOCUS_LOST, g.reason)
    }

    @Test
    fun `来电结束后焦点回来且界面允许：恢复 on`() {
        val g = gate(focusHeld = true, busyOwner = "other")
        assertTrue(g.on)
        assertEquals(MicGateResult.ON, g.result)
    }

    @Test
    fun `优先级：没通话压过离屏，离屏压过焦点`() {
        assertEquals(MicGateReason.NO_CALL, gate(uiAllows = false, focusHeld = false, callOn = false).reason)
        assertEquals(MicGateReason.UI_OFF, gate(uiAllows = false, focusHeld = false).reason)
    }

    @Test
    fun `原因标签只用于日志`() {
        assertEquals("通话中", MicGateReason.CALL_ON.label())
        assertEquals("没在通话", MicGateReason.NO_CALL.label())
        assertEquals("页面离屏/不在前台", MicGateReason.UI_OFF.label())
        assertEquals("焦点丢失", MicGateReason.FOCUS_LOST.label())
        assertEquals("被占用", MicGateReason.OCCUPIED.label())
    }
}
