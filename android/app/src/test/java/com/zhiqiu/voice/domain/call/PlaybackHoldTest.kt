package com.zhiqiu.voice.domain.call

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class PlaybackHoldTest {

    @Test
    fun `retain_ms 大于 0 起窗`() {
        val h = PlaybackHold()
        assertTrue(h.onInterrupt(8000))
        assertTrue(h.active)
        assertEquals(8000L, h.retainMs)
    }

    @Test
    fun `retain_ms 为 0 是普通打断`() {
        val h = PlaybackHold()
        assertFalse(h.onInterrupt(0))
        assertFalse(h.active)
    }

    @Test
    fun `resume 收口且只收一次`() {
        val h = PlaybackHold()
        h.onInterrupt(8000)
        assertTrue(h.onResume())
        assertFalse(h.active)
        assertFalse(h.onResume())
    }

    @Test
    fun `新世代音频到达收口`() {
        val h = PlaybackHold()
        h.onInterrupt(8000)
        assertTrue(h.onNewAudio())
        assertFalse(h.active)
    }

    @Test
    fun `超时收口`() {
        val h = PlaybackHold()
        h.onInterrupt(8000)
        assertTrue(h.onTimeout())
        assertFalse(h.active)
    }

    @Test
    fun `窗口未起时各收口事件都返回 false`() {
        val h = PlaybackHold()
        assertFalse(h.onResume())
        assertFalse(h.onNewAudio())
        assertFalse(h.onTimeout())
    }
}
