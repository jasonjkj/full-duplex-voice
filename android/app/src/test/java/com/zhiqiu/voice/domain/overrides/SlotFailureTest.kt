package com.zhiqiu.voice.domain.overrides

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/** 「档位装配失败 → 弹一次提示框」的判定（服务端不换档，让用户自己切）。 */
class SlotFailureTest {

    @Test
    fun `only slot codes trigger the dialog`() {
        assertEquals("asr", SlotFailure.of("asr"))
        assertEquals("tts", SlotFailure.of("tts"))
        assertEquals("llm", SlotFailure.of("llm"))
        // 其余服务端错误（轮次异常/鉴权等）照旧只进日志，不弹切档框
        assertNull(SlotFailure.of("turn"))
        assertNull(SlotFailure.of("auth"))
        assertNull(SlotFailure.of(null))
        assertNull(SlotFailure.of(""))
    }

    @Test
    fun `same slot is shown once per connection`() {
        val once = SlotFailure.Once()
        assertEquals("asr", once.claim("asr"))
        assertNull(once.claim("asr"))          // 每轮重报同一个失败，不再打扰
        assertEquals("tts", once.claim("tts")) // 别的槽位各自一次
        once.reset()                           // 重连 = 新的 ready，重新提示
        assertEquals("asr", once.claim("asr"))
    }

    @Test
    fun `non slot code is never claimed`() {
        val once = SlotFailure.Once()
        assertNull(once.claim("turn"))
        assertNull(once.claim(null))
    }
}
