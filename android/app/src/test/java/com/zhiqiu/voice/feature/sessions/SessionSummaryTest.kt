package com.zhiqiu.voice.feature.sessions

import com.zhiqiu.voice.data.Conversation
import com.zhiqiu.voice.data.Msg
import com.zhiqiu.voice.data.ROLE_ASSISTANT
import com.zhiqiu.voice.data.ROLE_USER
import com.zhiqiu.voice.data.TYPE_IMAGE
import org.junit.Assert.assertEquals
import org.junit.Test

class SessionSummaryTest {

    private fun conv(vararg msgs: Msg) =
        Conversation(id = "c1", messages = msgs.toMutableList())

    @Test
    fun `超过上限的预览要截断并加省略号`() {
        val long = "一".repeat(50)
        assertEquals("一".repeat(39) + "…", previewText(long))
    }

    @Test
    fun `未超上限的预览原样返回且换行压成空格`() {
        assertEquals("你好 在吗", previewText("你好\n在吗"))
    }

    @Test
    fun `相邻消息间隔不超过上限才计入有效时长`() {
        // 0s → 30s → 60s：两段各 30s，共 60s
        val msgs = listOf(
            Msg(ROLE_USER, "a", ts = 0L),
            Msg(ROLE_ASSISTANT, "b", ts = 30_000L),
            Msg(ROLE_USER, "c", ts = 60_000L),
        )
        assertEquals(60_000L, talkDurationMs(msgs))
    }

    @Test
    fun `离开很久再回来不得计入时长`() {
        // 中间隔了 10 分钟：超过 60s 上限，整段不计
        val msgs = listOf(
            Msg(ROLE_USER, "a", ts = 0L),
            Msg(ROLE_ASSISTANT, "b", ts = 600_000L),
        )
        assertEquals(0L, talkDurationMs(msgs))
    }

    @Test
    fun `不足一分钟显示小于一分钟`() {
        assertEquals("<1 分钟", durationText(30_000L))
    }

    @Test
    fun `整分钟与小时分别展示`() {
        assertEquals("12 分钟", durationText(12 * 60_000L))
        assertEquals("1 小时", durationText(60 * 60_000L))
        assertEquals("1 小时 5 分", durationText(65 * 60_000L))
    }

    @Test
    fun `正式摘要等于截断预览加时长`() {
        // 每分钟一条（间隔都在 60s 上限内），共 2 分钟
        val c = conv(
            Msg(ROLE_USER, "今天天气怎么样", ts = 0L),
            Msg(ROLE_ASSISTANT, "今天晴，风不大。", ts = 60_000L),
            Msg(ROLE_USER, "那出门要带伞吗", ts = 120_000L),
        )
        assertEquals("那出门要带伞吗 · 2 分钟", sessionSummary(c))
    }

    @Test
    fun `图片消息用占位文案且不混入正文`() {
        val c = conv(Msg(ROLE_USER, "/tmp/a.jpg", ts = 0L, type = TYPE_IMAGE))
        assertEquals("[图片]", sessionSummary(c))
    }

    @Test
    fun `空会话摘要为空串`() {
        assertEquals("", sessionSummary(conv()))
    }
}
