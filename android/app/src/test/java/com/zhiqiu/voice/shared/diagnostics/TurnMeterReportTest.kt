package com.zhiqiu.voice.shared.diagnostics

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * 诊断耗时行的格式契约钉现状（R7）：缺段不显示缺项、≥10s 用整秒、全空给空串。
 * 这些只在设置页角落显示，真机上很难回归，靠这组用例兜住。
 */
class TurnMeterReportTest {

    @Test
    fun `四段齐全按固定顺序用 · 连接`() {
        val r = TurnMeter.Report(asrMs = 900, llmMs = 6200, ttsMs = 500, totalMs = 7600)
        assertEquals("识别 0.9s · 思考 6.2s · 合成 0.5s · 共 7.6s", r.text())
    }

    @Test
    fun `缺段就不显示缺项，不补零也不猜`() {
        assertEquals("识别 0.9s", TurnMeter.Report(asrMs = 900, llmMs = null, ttsMs = null, totalMs = null).text())
        assertEquals("共 7.6s", TurnMeter.Report(asrMs = null, llmMs = null, ttsMs = null, totalMs = 7600).text())
    }

    @Test
    fun `十秒及以上用整秒，不保留小数`() {
        val r = TurnMeter.Report(asrMs = 10_000, llmMs = 12_300, ttsMs = 9000, totalMs = 22_300)
        assertEquals("识别 10s · 思考 12s · 合成 9.0s · 共 22s", r.text())
    }

    @Test
    fun `全空给空串，调用方自行决定回落`() {
        assertEquals("", TurnMeter.Report(asrMs = null, llmMs = null, ttsMs = null, totalMs = null).text())
    }
}
