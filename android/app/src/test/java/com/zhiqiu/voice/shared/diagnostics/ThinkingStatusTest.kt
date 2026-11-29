package com.zhiqiu.voice.shared.diagnostics

import org.junit.Assert.assertEquals
import org.junit.Test

class ThinkingStatusTest {

    @Test
    fun elapsed_zero_before_start() {
        assertEquals(0L, ThinkingStatus.elapsedSec(0L, 5_000L))
        assertEquals(0L, ThinkingStatus.elapsedSec(2_000L, 1_000L))
    }

    @Test
    fun elapsed_whole_seconds() {
        assertEquals(0L, ThinkingStatus.elapsedSec(1_000L, 1_999L))
        assertEquals(12L, ThinkingStatus.elapsedSec(1_000L, 13_200L))
    }

    @Test
    fun line_with_brain() {
        assertEquals("思考中 · Gateway · 12秒", ThinkingStatus.line("Gateway", 12))
    }

    @Test
    fun line_without_brain() {
        assertEquals("思考中 · 0秒", ThinkingStatus.line("", 0))
    }
}
