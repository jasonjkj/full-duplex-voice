package com.zhiqiu.voice.feature.chat

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/** 逐句字幕：在整段回复里定位「正在播的那一句」。 */
class SubtitleHighlightTest {

    private val sentences = listOf("第一句。", "第二句。", "第三句。")

    @Test
    fun locatesSpeakingSentence() {
        val r = sentenceRange("第一句。第二句。第三句。", sentences, 1)
        assertEquals(HighlightRange(4, 8), r)
    }

    @Test
    fun returnsNullWhenBodyHasNotCaughtUp() {
        // delta 还没到：宁可不亮，也不能亮错位置
        assertNull(sentenceRange("第一句。", sentences, 2))
    }

    @Test
    fun returnsNullOutOfBounds() {
        assertNull(sentenceRange("第一句。", sentences, 3))
        assertNull(sentenceRange("第一句。", sentences, -1))
    }

    @Test
    fun handlesRepeatedSentenceText() {
        val dup = listOf("好。", "好。")
        assertEquals(HighlightRange(2, 4), sentenceRange("好。好。", dup, 1))
    }

    @Test
    fun worksWhenBodyIsOnlyTailAfterMedia() {
        // 中途插了图片，气泡正文只剩后半段
        assertEquals(HighlightRange(0, 4), sentenceRange("第二句。", sentences, 1))
    }

    @Test
    fun returnsNullWhenSentenceBlank() {
        assertNull(sentenceRange("第一句。", listOf("第一句。", "  "), 1))
    }
}
