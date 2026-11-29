package com.zhiqiu.voice.shared.status

import com.zhiqiu.voice.R
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class StageBarTest {

    @Test
    fun `聆听与转写都算听到`() {
        assertEquals(TurnStage.HEARD, stageOf("listening"))
        assertEquals(TurnStage.HEARD, stageOf("transcribing"))
    }

    @Test
    fun `思考与说话各归各段`() {
        assertEquals(TurnStage.THINKING, stageOf("thinking"))
        assertEquals(TurnStage.SPEAKING, stageOf("speaking"))
    }

    @Test
    fun `待机与未知状态不高亮任何段`() {
        // 双面用例：认不出时绝不能默认落到第一段（否则会假装用户在说话）
        assertNull(stageOf("idle"))
        assertNull(stageOf(""))
        assertNull(stageOf("warming"))
        assertEquals(StageBarState(null), stageBar("idle", 9_999L))
    }

    @Test
    fun `不足两秒不带秒数`() {
        assertEquals(StageBarState(TurnStage.THINKING, null), stageBar("thinking", 1_999L))
    }

    @Test
    fun `满两秒起带整秒等待指示`() {
        assertEquals(StageBarState(TurnStage.THINKING, 2L), stageBar("thinking", 2_000L))
        assertEquals(StageBarState(TurnStage.SPEAKING, 5L), stageBar("speaking", 5_900L))
    }

    @Test
    fun `三段各有文案资源`() {
        assertEquals(R.string.stage_heard, stageLabelRes(TurnStage.HEARD))
        assertEquals(R.string.stage_thinking, stageLabelRes(TurnStage.THINKING))
        assertEquals(R.string.stage_speaking, stageLabelRes(TurnStage.SPEAKING))
    }
}
