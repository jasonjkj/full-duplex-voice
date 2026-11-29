package com.zhiqiu.voice.shared.diagnostics

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** 日志页的数据源：有界（不撑爆内存）、可复制、清空彻底。 */
class VoiceLogTest {

    @Test
    fun keepsOnlyLatestLines() {
        VoiceLog.clear()
        repeat(1200) { VoiceLog.log("line-$it") }
        val lines = VoiceLog.snapshot()
        assertEquals(500, lines.size)
        assertEquals("line-700", lines.first().text)      // 最早的 700 条被挤掉
        assertEquals("line-1199", lines.last().text)
        VoiceLog.clear()
    }

    @Test
    fun sameTextWithinOneSecondIsDeduped() {
        VoiceLog.clear()
        repeat(10) { VoiceLog.log("预热中：asr，期间语音不入识别") }
        assertEquals(1, VoiceLog.snapshot().size)
        VoiceLog.log("预热中：asr，期间语音不入识别", err = true)   // err 级别不同 = 不算重复
        assertEquals(2, VoiceLog.snapshot().size)
        VoiceLog.clear()
    }

    @Test
    fun errorLinesAreMarkedInText() {
        VoiceLog.clear()
        VoiceLog.log("ok")
        VoiceLog.log("boom", err = true)
        val text = VoiceLog.text()
        assertTrue(text.lines().any { it.contains("[E] boom") })
        assertTrue(text.lines().any { it.contains("ok") })
        VoiceLog.clear()
        assertEquals(0, VoiceLog.snapshot().size)
    }

    @Test
    fun onChangeFiresOnWriteAndClear() {
        VoiceLog.clear()
        var hits = 0
        VoiceLog.onChange = { hits++ }
        VoiceLog.log("x")
        VoiceLog.clear()
        VoiceLog.onChange = null
        assertEquals(2, hits)
    }
}
