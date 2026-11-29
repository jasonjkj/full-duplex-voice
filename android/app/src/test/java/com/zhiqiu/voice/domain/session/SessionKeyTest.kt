package com.zhiqiu.voice.domain.session

import com.zhiqiu.voice.protocol.ClientMsgs
import com.zhiqiu.voice.protocol.ServerEvent
import com.zhiqiu.voice.protocol.ServerEvents
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * reset 路径的会话键采纳（R1）。
 *
 * 被测的是一条端到端的**纯逻辑链**（引擎里那两行就是这三个函数的串联）：
 *   `state` 帧解析 → [SessionKey.adopt] → 下次 hello 带出去的 `session_id`。
 * 引擎层（`VoiceEngine.handleEvent`）只负责把 `Ui.SessionId` 转给宿主落盘，
 * 宿主再用 `connConvId` 限定写哪条会话（隔离见 `ConversationStoreTest`）。
 */
class SessionKeyTest {

    private fun resetFrame(json: String): ServerEvent.State =
        ServerEvents.parse(json) as ServerEvent.State

    @Test
    fun `reset 下发的 session id 被采纳并存下来`() {
        val ev = resetFrame("""{"type":"session.state","v":"idle","session_id":"android:new1"}""")
        assertEquals("android:new1", ev.sessionId)
        assertEquals("android:new1", SessionKey.adopt("android:old", ev.sessionId))
    }

    @Test
    fun `采纳后的重连带新 id 旧 id 不会被带回`() {
        val last = SessionKey.adopt(
            "android:old",
            resetFrame("""{"type":"session.state","v":"idle","session_id":"android:new1"}""").sessionId
        )
        val hello = ClientMsgs.hello(listOf("pcm"), last)
        assertTrue(hello.contains("\"session_id\":\"android:new1\""))
        assertFalse(hello.contains("android:old"))
    }

    @Test
    fun `未下发 id 时本地不变`() {
        val ev = resetFrame("""{"type":"session.state","v":"idle"}""")
        assertNull(ev.sessionId)
        assertEquals("android:old", SessionKey.adopt("android:old", ev.sessionId))
        // 空串 / 纯空白同样不算下发
        assertEquals("android:old", SessionKey.adopt("android:old", ""))
        assertEquals("android:old", SessionKey.adopt("android:old", "   "))
    }

    @Test
    fun `本地本来没有 id 且未下发时仍为空`() {
        val ev = resetFrame("""{"type":"session.state","v":"idle"}""")
        assertNull(SessionKey.adopt(null, ev.sessionId))
        // 没带 session_id 的 hello 不带该字段（缺省行为零变化）
        assertFalse(ClientMsgs.hello(listOf("pcm"), SessionKey.adopt(null, null))
            .contains("session_id"))
    }
}
