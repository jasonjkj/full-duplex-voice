package com.zhiqiu.voice.audio

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 通话提示音状态断言：焦点失败不误播、引擎侧挂断静默清零、再接通能正常播。
 */
class CallToneStateTest {

    @Test
    fun `引擎侧挂断静默清零且不补挂断音`() {
        val s = CallToneState()
        assertTrue(s.onMicStart())        // 接通：响接通音
        s.onEngineHangup()
        assertFalse(s.established)
        assertFalse("引擎侧挂断不得再补一声挂断音", s.onHangup())
    }

    @Test
    fun `引擎侧挂断后再次接通能正常播接通音`() {
        val s = CallToneState()
        s.onMicStart()
        s.onEngineHangup()
        assertTrue("重新接通应重新响接通音", s.onMicStart())
    }

    @Test
    fun `重复开麦不重复响接通音`() {
        val s = CallToneState()
        assertTrue(s.onMicStart())
        assertFalse("切页/焦点恢复的重复开麦不再响", s.onMicStart())
    }

    @Test
    fun `没接通过就挂断不响挂断音`() {
        val s = CallToneState()
        assertFalse("焦点被拒打不出去，不该补挂断音", s.onHangup())
    }
}
