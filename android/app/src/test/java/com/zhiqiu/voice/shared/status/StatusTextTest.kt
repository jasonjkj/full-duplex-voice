package com.zhiqiu.voice.shared.status

import com.zhiqiu.voice.R

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * 状态文案与诊断行组合钉现状（R7 抽取前先写）。
 *
 * 现状要点：思考态才拼「思考中 … 秒」，说话态在关键词打断档位下给「说『打断』也能停」，
 * 其余一律落到状态表；诊断行有本轮快照就显示耗时分解，没有就回落状态文案（不显示上一轮数字）。
 */
class StatusTextTest {

    @Test
    fun `思考态走秒表拼装分支`() {
        assertEquals(TurnLabelKind.THINKING, turnLabelKind("thinking", bargeKeyword = true))
        assertEquals(TurnLabelKind.THINKING, turnLabelKind("thinking", bargeKeyword = false))
    }

    @Test
    fun `说话态在关键词档位下给打断提示`() {
        assertEquals(TurnLabelKind.SPEAKING_HINT, turnLabelKind("speaking", bargeKeyword = true))
    }

    @Test
    fun `说话态在能量档位下落到状态表（不给打断提示）`() {
        assertEquals(TurnLabelKind.STATE, turnLabelKind("speaking", bargeKeyword = false))
    }

    @Test
    fun `聆听与待机都落到状态表`() {
        assertEquals(TurnLabelKind.STATE, turnLabelKind("listening", bargeKeyword = true))
        assertEquals(TurnLabelKind.STATE, turnLabelKind("idle", bargeKeyword = true))
        assertEquals(TurnLabelKind.STATE, turnLabelKind("", bargeKeyword = true))
    }

    @Test
    fun `大脑简称映射，认不出回 0`() {
        assertEquals(R.string.state_brain_ark, brainShortRes("ark"))
        assertEquals(R.string.state_brain_gateway, brainShortRes("gateway"))
        assertEquals(0, brainShortRes(""))
        assertEquals(0, brainShortRes("some-new-brain"))
    }

    @Test
    fun `诊断行有快照就用耗时分解`() {
        val r = com.zhiqiu.voice.shared.diagnostics.TurnMeter.Report(asrMs = 900, llmMs = 6200, ttsMs = 500, totalMs = 7600)
        assertEquals("识别 0.9s · 思考 6.2s · 合成 0.5s · 共 7.6s", diagTimingText(r, "思考中"))
    }

    @Test
    fun `诊断行没快照就回落状态文案，不显示上一轮数字`() {
        assertEquals("聆听中", diagTimingText(null, "聆听中"))
    }
}
