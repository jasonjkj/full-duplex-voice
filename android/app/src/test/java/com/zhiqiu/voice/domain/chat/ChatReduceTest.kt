package com.zhiqiu.voice.domain.chat

import com.zhiqiu.voice.data.ConversationStore
import com.zhiqiu.voice.data.ROLE_ASSISTANT
import com.zhiqiu.voice.data.ROLE_USER
import com.zhiqiu.voice.domain.session.RestoreSnapshot
import com.zhiqiu.voice.domain.session.reduceRestore
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/**
 * 消息流渲染判定测试（纯 JVM，不碰 View / Context）。
 *
 * **这些用例钉的是 MainActivity 现有行为，不是「应该是什么」**：
 * 归属、typing 与 partial 的显示条件、空草稿不渲染历史、草稿切走后回来为空，
 * 全部按 2026-11-04 搬码前的代码逐条转写。发现疑似 bug 只记录，不在这里改。
 */
class ChatReduceTest {

    private fun snap(
        active: String = "A",
        turn: String? = null,
        pending: String? = null,
        echo: String? = null,
        stream: String? = null,
        streamEmpty: Boolean = true,
        partial: Boolean = false,
    ) = ChatSnapshot(
        activeId = active,
        turnConvId = turn,
        pendingConvId = pending,
        pendingLocalConvId = echo,
        streamConvId = stream,
        streamTextEmpty = streamEmpty,
        hasPartialUser = partial,
    )

    private fun restore(
        active: String = "A",
        count: Int = 0,
        stream: String? = null,
        streamEmpty: Boolean = true,
        last: String = "idle",
        mic: Boolean = false,
        turn: String? = null,
        pending: String? = null,
    ) = reduceRestore(
        RestoreSnapshot(
            activeId = active,
            messageCount = count,
            streamConvId = stream,
            streamTextEmpty = streamEmpty,
            lastState = last,
            micOn = mic,
            turnConvId = turn,
            pendingConvId = pending,
        )
    )

    // ------------------------------------------------------------ 归属：回答写回发起轮次
    @Test
    fun `delta 无归属时捕获当前会话并立即画`() {
        val step = reduceChat(ChatEvent.Delta("你好"), snap(active = "A"))
        assertEquals("A", step.turnConvId)
        assertEquals("A", step.streamConvId)
        assertEquals("你好", step.appendStreamText)
        assertTrue(step.resetStreamText)   // 从没接流过：先清空再累积
        assertEquals(
            listOf(ChatAction.HideTyping, ChatAction.PushDelta("你好")),
            step.actions,
        )
    }

    @Test
    fun `delta 已切走会话：只累积不画，归属不变`() {
        val step = reduceChat(ChatEvent.Delta("答"), snap(active = "B", turn = "A"))
        assertEquals("A", step.turnConvId)
        assertEquals("A", step.streamConvId)
        assertEquals("答", step.appendStreamText)
        assertTrue("切走后不得落到新会话的气泡流", step.actions.isEmpty())
    }

    @Test
    fun `delta 切回原会话：接着原流累积，不清空已收全文`() {
        val step = reduceChat(
            ChatEvent.Delta("续"),
            snap(active = "A", turn = "A", stream = "A", streamEmpty = false),
        )
        assertEquals("A", step.streamConvId)
        assertFalse("同一会话续流必须保留已收全文", step.resetStreamText)
        assertEquals("续", step.appendStreamText)
        assertTrue(step.actions.contains(ChatAction.PushDelta("续")))
    }

    @Test
    fun `done 写回发起轮次的会话而不是当前会话`() {
        val step = reduceChat(ChatEvent.Done("完整回答"), snap(active = "B", turn = "A"))
        assertTrue(step.actions.contains(ChatAction.DropFrame))
        assertTrue(step.actions.contains(ChatAction.PersistAppend("A", ROLE_ASSISTANT, "完整回答")))
        assertFalse(step.actions.any { it is ChatAction.FinalizeStream })
        assertNull("轮次结束后归属必须清空", step.turnConvId)
        assertNull(step.streamConvId)
        assertTrue(step.resetStreamText)
    }

    @Test
    fun `done 在当前会话：先 flush 再定稿再落库`() {
        val step = reduceChat(ChatEvent.Done("全文"), snap(active = "A", turn = "A"))
        assertEquals(
            listOf(
                ChatAction.HideTyping,
                ChatAction.FlushFrame,
                ChatAction.FinalizeStream("全文"),
                ChatAction.PersistAppend("A", ROLE_ASSISTANT, "全文"),
                ChatAction.RefreshEmpty,
                ChatAction.Scroll(false),
            ),
            step.actions,
        )
        assertNull(step.turnConvId)
        assertNull(step.streamConvId)
    }

    @Test
    fun `done 无归属时回落当前会话`() {
        val step = reduceChat(ChatEvent.Done("答"), snap(active = "B"))
        assertTrue(step.actions.contains(ChatAction.PersistAppend("B", ROLE_ASSISTANT, "答")))
    }

    @Test
    fun `done 的 displayText 只用于定稿气泡，台账仍存原文`() {
        val step = reduceChat(
            ChatEvent.Done("原文。下一句。", displayText = "原文。\n\n下一句。"),
            snap(active = "A", turn = "A"),
        )
        assertTrue(step.actions.contains(ChatAction.FinalizeStream("原文。\n\n下一句。")))
        assertTrue(step.actions.contains(ChatAction.PersistAppend("A", ROLE_ASSISTANT, "原文。下一句。")))
    }

    @Test
    fun `done 空全文不落库也不生成正文`() {
        val step = reduceChat(ChatEvent.Done(""), snap(active = "A", turn = "A"))
        assertTrue(step.actions.contains(ChatAction.FinalizeStream(null)))
        assertFalse(step.actions.any { it is ChatAction.PersistAppend })
    }

    // ------------------------------------------------------------ 打断：封口旧气泡
    @Test
    fun `出声期打断：标最后一条并封口旧流，后续回答另起一条`() {
        val step = reduceChat(
            ChatEvent.Interrupt(speaking = true),
            snap(active = "A", turn = "A", stream = "A", streamEmpty = false),
        )
        assertEquals(
            listOf(
                ChatAction.MarkInterrupted(canMarkLast = true),
                ChatAction.EndStream,
            ),
            step.actions,
        )
        assertNull("被打断的轮次已死，不能再把后续事件归给它", step.turnConvId)
        assertNull("在途流封口，下一轮必须重新开流", step.streamConvId)
        assertTrue("旧全文不许带到下一轮（切会话再回来会接成两轮串字）", step.resetStreamText)
    }

    @Test
    fun `思考期打断：不标记任何旧回答，只清在途归属`() {
        val step = reduceChat(
            ChatEvent.Interrupt(speaking = false),
            snap(active = "A", turn = "A"),
        )
        assertEquals(
            listOf(
                ChatAction.MarkInterrupted(canMarkLast = false),
                ChatAction.EndStream,
            ),
            step.actions,
        )
        assertNull(step.turnConvId)
        assertNull(step.streamConvId)
        assertTrue(step.resetStreamText)
    }

    @Test
    fun `打字打断：新轮归属接管 pending，不回落当前会话`() {
        // 场景：在会话 A 打字时打断上一轮，随后切到 B；A 的回答不许落到 B
        val step = reduceChat(
            ChatEvent.Interrupt(speaking = false),
            snap(active = "B", turn = "A", pending = "A"),
        )
        assertEquals("A", step.turnConvId)
        assertEquals("A", step.pendingConvId)
        assertNull(step.streamConvId)
    }

    // ------------------------------------------------------------ typing 的显示条件
    @Test
    fun `thinking 且本轮归属当前会话：挂三点并滚到底`() {
        val step = reduceChat(ChatEvent.State("thinking"), snap(active = "A", turn = "A"))
        assertEquals(listOf(ChatAction.ShowTyping, ChatAction.RefreshEmpty, ChatAction.Scroll(false)), step.actions)
    }

    @Test
    fun `thinking 但归属别的会话：摘掉三点、不滚`() {
        val step = reduceChat(ChatEvent.State("thinking"), snap(active = "A", turn = "B"))
        assertEquals(listOf(ChatAction.HideTyping, ChatAction.RefreshEmpty), step.actions)
    }

    @Test
    fun `thinking 且本轮归属未知：挂三点`() {
        val step = reduceChat(ChatEvent.State("thinking"), snap(active = "A"))
        assertTrue(step.actions.contains(ChatAction.ShowTyping))
    }

    @Test
    fun `pending 归属同样决定三点显隐`() {
        val show = reduceChat(ChatEvent.State("thinking"), snap(active = "A", pending = "A"))
        assertTrue(show.actions.contains(ChatAction.ShowTyping))
        val hide = reduceChat(ChatEvent.State("thinking"), snap(active = "A", pending = "B"))
        assertTrue(hide.actions.contains(ChatAction.HideTyping))
    }

    @Test
    fun `非 thinking 状态一律摘三点`() {
        for (s in listOf("listening", "speaking", "idle")) {
            val step = reduceChat(ChatEvent.State(s), snap(active = "A", turn = "A"))
            assertEquals("状态=$s", listOf(ChatAction.HideTyping, ChatAction.RefreshEmpty), step.actions)
        }
    }

    // ------------------------------------------------------------ partial 的显示条件
    @Test
    fun `partial 首见：捕获归属并显示未定稿气泡`() {
        val step = reduceChat(ChatEvent.Transcript("你", final = false), snap(active = "A"))
        assertEquals("A", step.pendingConvId)
        assertEquals(
            listOf(ChatAction.ShowPartialUser("你"), ChatAction.RefreshEmpty, ChatAction.Scroll(false)),
            step.actions,
        )
    }

    @Test
    fun `partial 用户已切走：不画不建气泡，归属留在原会话`() {
        val step = reduceChat(ChatEvent.Transcript("你", final = false), snap(active = "B", pending = "A"))
        assertEquals("A", step.pendingConvId)
        assertTrue(step.actions.isEmpty())
    }

    @Test
    fun `final 可见且有未定稿：原地提交并落库，不新增气泡`() {
        val step = reduceChat(
            ChatEvent.Transcript("你好", final = true),
            snap(active = "A", pending = "A", partial = true),
        )
        assertEquals(
            listOf(
                ChatAction.CommitPartialUser("你好"),
                ChatAction.PersistAppend("A", ROLE_USER, "你好"),
                ChatAction.RefreshEmpty,
                ChatAction.Scroll(true),
            ),
            step.actions,
        )
        assertEquals("A", step.turnConvId)
        assertNull(step.pendingConvId)
    }

    @Test
    fun `final 可见但无未定稿：新增气泡并落库`() {
        val step = reduceChat(
            ChatEvent.Transcript("你好", final = true),
            snap(active = "A", pending = "A", partial = false),
        )
        assertEquals(
            listOf(
                ChatAction.PersistAppend("A", ROLE_USER, "你好"),
                ChatAction.AddUserBubble("你好"),
                ChatAction.RefreshEmpty,
                ChatAction.Scroll(true),
            ),
            step.actions,
        )
        assertEquals("A", step.turnConvId)
    }

    @Test
    fun `final 不可见：只落库，不新增气泡也不提交`() {
        val step = reduceChat(
            ChatEvent.Transcript("你好", final = true),
            snap(active = "B", pending = "A", partial = true),
        )
        assertFalse(step.actions.any { it is ChatAction.AddUserBubble })
        assertFalse(step.actions.any { it is ChatAction.CommitPartialUser })
        assertTrue(step.actions.contains(ChatAction.PersistAppend("A", ROLE_USER, "你好")))
        assertEquals("A", step.turnConvId)
        assertNull(step.pendingConvId)
        assertNull(step.pendingLocalConvId)
    }

    @Test
    fun `final 空文本：撤掉未定稿且不设本轮归属`() {
        val step = reduceChat(
            ChatEvent.Transcript("", final = true),
            snap(active = "A", pending = "A", partial = true),
        )
        assertEquals(listOf(ChatAction.DropPartialUser, ChatAction.RefreshEmpty), step.actions)
        assertNull("空定稿不建轮次", step.turnConvId)
        assertNull(step.pendingConvId)
    }

    @Test
    fun `final 空文本且不可见：只刷新空态`() {
        val step = reduceChat(
            ChatEvent.Transcript("  ", final = true),
            snap(active = "B", pending = "A", partial = true),
        )
        assertEquals(listOf(ChatAction.RefreshEmpty), step.actions)
        assertNull(step.turnConvId)
    }

    @Test
    fun `final 本地回声可见：替换最后一条用户气泡并回填会话`() {
        val step = reduceChat(
            ChatEvent.Transcript("识别文本", final = true),
            snap(active = "A", pending = "A", echo = "A"),
        )
        assertEquals(
            listOf(
                ChatAction.DropPartialUser,
                ChatAction.ReplaceLastUserBubble("识别文本"),
                ChatAction.PersistReplaceLastUser("A", "识别文本"),
                ChatAction.RefreshEmpty,
                ChatAction.Scroll(true),
            ),
            step.actions,
        )
        assertEquals("A", step.turnConvId)
    }

    @Test
    fun `final 本地回声不可见：只回填会话不动当前气泡`() {
        val step = reduceChat(
            ChatEvent.Transcript("识别文本", final = true),
            snap(active = "B", pending = "A", echo = "A"),
        )
        assertFalse(step.actions.any { it is ChatAction.ReplaceLastUserBubble })
        assertTrue(step.actions.contains(ChatAction.PersistReplaceLastUser("A", "识别文本")))
        assertEquals("A", step.turnConvId)
        assertNull(step.pendingLocalConvId)
    }

    // ------------------------------------------------------------ 切会话恢复：空会话不渲染历史
    @Test
    fun `空会话恢复：不渲染历史、空态可见`() {
        val step = restore(active = "A", count = 0)
        assertTrue("空会话必须显示空态", step.emptyVisible)
        assertFalse(step.replayStreamText)
        assertFalse(step.showTyping)
    }

    @Test
    fun `切回在途回答的会话：接回已收全文，不挂三点`() {
        val step = restore(active = "A", count = 2, stream = "A", streamEmpty = false, last = "thinking", mic = true, turn = "A")
        assertTrue(step.replayStreamText)
        assertFalse("已经在画流式气泡，不能再挂三点", step.showTyping)
        assertFalse(step.emptyVisible)
    }

    @Test
    fun `thinking 中切回发起会话：把三点补回来`() {
        val step = restore(active = "A", count = 2, last = "thinking", mic = true, turn = "A")
        assertTrue(step.showTyping)
        assertFalse(step.replayStreamText)
    }

    @Test
    fun `切回与在途回答无关的会话：不接流也不补三点`() {
        val step = restore(active = "B", count = 1, stream = "A", streamEmpty = false, last = "thinking", mic = true, turn = "A")
        assertFalse(step.replayStreamText)
        assertFalse(step.showTyping)
    }

    @Test
    fun `挂断后（micOn=false）thinking 残留也不补三点`() {
        val step = restore(active = "A", count = 1, last = "thinking", mic = false, turn = "A")
        assertFalse(step.showTyping)
    }

    // ------------------------------------------------------------ 草稿：切走后回来是空输入框
    @Test
    fun `草稿被切走后回来是空会话，不渲染任何历史`() {
        val store = ConversationStore(File(createTempDir(), "sessions.json"), 10).apply { load() }
        val talking = store.active()
        store.append(talking.id, ROLE_USER, "先聊一句")
        val draft = store.create()                    // 新建草稿（没说一句话）
        store.setActive(talking.id)                   // 切走草稿：草稿即丢弃

        assertNull("切走后草稿不得复活", store.get(draft.id))
        assertEquals(talking.id, store.active().id)

        val back = store.create()                     // 再点新建：新草稿，仍是空的
        val step = restore(active = back.id, count = back.messages.size)
        assertTrue(step.emptyVisible)
        assertFalse(step.replayStreamText)
        assertFalse(step.showTyping)
    }

    // ------------------------------------------------------------ 流式首片可见性：纯空白不建气泡
    @Test
    fun `纯空白首片不算可见：不建气泡`() {
        for (blank in listOf("", "\n", "\n\n", " \n\t")) {
            assertFalse("空白=${blank.replace("\n", "\\n")}", hasVisibleText(blank))
        }
    }

    @Test
    fun `出现第一个非空白字符就算可见：建气泡`() {
        assertTrue(hasVisibleText("你"))
        assertTrue("前导换行不影响判定", hasVisibleText("\n\n你"))
        assertTrue("标点也算可见", hasVisibleText("。"))
    }
}
