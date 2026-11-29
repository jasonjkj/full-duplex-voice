package com.zhiqiu.voice.domain.session

import com.zhiqiu.voice.domain.chat.ChatStep
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 轮次归属所有者：钉住「切会话不串字、挂断只作废在途、断链全清」三条语义。
 *
 * 这些行为与 B4 搬码前 `MainActivity` 的直写字段一一对应（含 `resetStreamText` 先清后 append 的顺序）。
 */
class TurnOwnershipTest {

    private fun step(
        turn: String? = null,
        pending: String? = null,
        local: String? = null,
        stream: String? = null,
        reset: Boolean = false,
        append: String? = null,
    ) = ChatStep(turnConvId = turn, pendingConvId = pending, pendingLocalConvId = local,
        streamConvId = stream, resetStreamText = reset, appendStreamText = append,
        actions = emptyList())

    @Test
    fun `applyStep 覆盖归属字段`() {
        val t = TurnOwnership()
        t.applyStep(step(turn = "A", pending = "A", local = "A", stream = "A"))
        assertEquals("A", t.turnConvId)
        assertEquals("A", t.pendingConvId)
        assertEquals("A", t.pendingLocalConvId)
        assertEquals("A", t.streamConvId)
    }

    @Test
    fun `applyStep 先清空再追加累计文本`() {
        val t = TurnOwnership()
        t.applyStep(step(reset = true, append = "半"))
        assertEquals("半", t.streamText.toString())
        t.applyStep(step(append = "截"))
        assertEquals("半截", t.streamText.toString())
        t.applyStep(step(reset = true, append = "新一轮"))
        assertEquals("新一轮", t.streamText.toString())
    }

    @Test
    fun `挂断只清待回填与在途，保留本轮回答归属给 Done 收尾`() {
        val t = TurnOwnership()
        t.applyStep(step(turn = "A", pending = "A", local = "A", stream = "A", reset = true, append = "x"))
        t.clearPendingAndStream()
        assertEquals("A", t.turnConvId)
        assertNull(t.pendingConvId)
        assertNull(t.pendingLocalConvId)
        assertNull(t.streamConvId)
        assertTrue(t.streamText.isEmpty())
    }

    @Test
    fun `断链 reset 清掉全部归属`() {
        val t = TurnOwnership()
        t.applyStep(step(turn = "A", pending = "A", local = "A", stream = "A", append = "x"))
        t.reset()
        assertNull(t.turnConvId)
        assertNull(t.pendingConvId)
        assertNull(t.pendingLocalConvId)
        assertNull(t.streamConvId)
        assertTrue(t.streamText.isEmpty())
    }

    @Test
    fun `snapshot 原样映射且不泄漏可变文本`() {
        val t = TurnOwnership()
        t.applyStep(step(turn = "A", stream = "A", append = "半"))
        val s = t.snapshot(activeId = "B", hasPartialUser = true)
        assertEquals("B", s.activeId)
        assertEquals("A", s.turnConvId)
        assertEquals("A", s.streamConvId)
        assertEquals(false, s.streamTextEmpty)
        assertEquals(true, s.hasPartialUser)
    }
}
