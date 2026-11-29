package com.zhiqiu.voice.feature.chat

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/** 气泡标记判定：草稿态 / 被打断态 / 都不带。 */
class ChatBadgeTest {

    @Test
    fun plainMessageHasNoBadge() {
        val look = bubbleLook(isPartial = false, isInterrupted = false)
        assertEquals(BubbleBadge.NONE, look.badge)
        assertEquals(1.0f, look.dim, 0.001f)
    }

    @Test
    fun partialUserBubbleIsDraft() {
        val look = bubbleLook(isPartial = true, isInterrupted = false)
        assertEquals(BubbleBadge.DRAFT, look.badge)
        assertTrue(look.dim < 1.0f)
    }

    @Test
    fun interruptedAssistantBubbleIsMarked() {
        val look = bubbleLook(isPartial = false, isInterrupted = true)
        assertEquals(BubbleBadge.INTERRUPTED, look.badge)
        assertTrue(look.dim < 1.0f)
    }

    @Test
    fun draftWinsWhenBothApply() {
        val look = bubbleLook(isPartial = true, isInterrupted = true)
        assertEquals(BubbleBadge.DRAFT, look.badge)
    }

    @Test
    fun dimKeepsTextReadable() {
        // 淡过头正文就糊了，0.6 是对比度下限
        assertTrue(bubbleLook(true, false).dim >= 0.6f)
        assertTrue(bubbleLook(false, true).dim >= 0.6f)
    }
}
