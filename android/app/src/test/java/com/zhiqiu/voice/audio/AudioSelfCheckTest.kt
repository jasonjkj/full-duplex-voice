package com.zhiqiu.voice.audio

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** 二期-1 前半：自检日志必须一眼看出「有没有 AEC / 是否降级 / 音频模式 / 是否外放」。 */
class AudioSelfCheckTest {

    private fun snap(
        aec: Boolean = true,
        degrade: String? = null
    ) = AudioSelfCheck(
        model = "Pixel 7",
        sdk = 34,
        source = if (degrade == null) "VOICE_COMMUNICATION" else "MIC",
        aec = aec,
        ns = true,
        agc = false,
        mode = "NORMAL",
        speaker = true,
        degrade = degrade
    )

    @Test
    fun lineCarriesAllSevenFields() {
        val line = snap().line()
        assertTrue(line, line.startsWith("[自检] 采集 "))
        listOf("model=Pixel 7", "sdk=34", "source=VOICE_COMMUNICATION",
            "AEC=有", "NS=有", "AGC=无", "mode=NORMAL", "外放=有").forEach {
            assertTrue("缺字段 $it：$line", line.contains(it))
        }
    }

    @Test
    fun degradeIsInlinedNextToSource() {
        val line = snap(aec = false, degrade = "VOICE_COMMUNICATION 不可用").line()
        assertTrue(line, line.contains("source=MIC(降级:VOICE_COMMUNICATION 不可用)"))
        assertTrue(line, line.contains("AEC=无"))
    }

    @Test
    fun speakerOffIsExplicit() {
        assertEquals(
            "[自检] 采集 model=Pixel 7 sdk=34 source=VOICE_COMMUNICATION AEC=有 NS=有 AGC=无 mode=NORMAL 外放=无",
            snap().copy(speaker = false).line()
        )
    }
}
