package com.zhiqiu.voice.shared.status

import com.zhiqiu.voice.R

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 标题栏通话键三态裁决（先写测试，再搬实现）。
 *
 * 关键语义：通话中永远优先于建链中（重连期间也能挂断）；未通话 = 无圈底的普通听筒；
 * 任何状态都不禁用（离线时点一下给 toast，而不是点了没反应）。
 */
class CallKeyVisualTest {

    @Test
    fun `离线未通话：普通听筒，描述说暂不可用`() {
        val v = callKeyVisual(micOn = false, connected = false, connecting = false)
        assertEquals(CallKeyState.IDLE, v.state)
        assertEquals(R.string.cd_call_offline, v.contentDescriptionRes)
        assertTrue(v.enabled)
    }

    @Test
    fun `在线未通话：普通听筒，描述说点按接通`() {
        val v = callKeyVisual(micOn = false, connected = true, connecting = false)
        assertEquals(CallKeyState.IDLE, v.state)
        assertEquals(R.string.cd_call_off, v.contentDescriptionRes)
        assertTrue(v.enabled)
    }

    @Test
    fun `建链中：进行中指示，不显示听筒`() {
        val v = callKeyVisual(micOn = false, connected = false, connecting = true)
        assertEquals(CallKeyState.CONNECTING, v.state)
        assertEquals(R.string.cd_call_connecting, v.contentDescriptionRes)
        assertTrue(v.enabled)
    }

    @Test
    fun `通话中：红色挂断`() {
        val v = callKeyVisual(micOn = true, connected = true, connecting = false)
        assertEquals(CallKeyState.IN_CALL, v.state)
        assertEquals(R.string.cd_call_on, v.contentDescriptionRes)
        assertTrue(v.enabled)
    }

    @Test
    fun `重连期间仍在通话：挂断优先，不许被进行中指示顶掉`() {
        val v = callKeyVisual(micOn = true, connected = false, connecting = true)
        assertEquals(CallKeyState.IN_CALL, v.state)
        assertEquals(R.string.cd_call_on, v.contentDescriptionRes)
    }

    @Test
    fun `通话中让出麦克风：报暂停而不是通话中`() {
        val v = callKeyVisual(micOn = true, connected = true, connecting = false, micAllowed = false)
        assertEquals(CallKeyState.SUSPENDED, v.state)
        assertEquals(R.string.cd_call_suspended, v.contentDescriptionRes)
        assertTrue(v.enabled)
    }

    @Test
    fun `暂停优先于建链中：重连期间也要能挂断`() {
        val v = callKeyVisual(micOn = true, connected = false, connecting = true, micAllowed = false)
        assertEquals(CallKeyState.SUSPENDED, v.state)
        assertEquals(R.string.cd_call_suspended, v.contentDescriptionRes)
    }

    @Test
    fun `任何状态都不禁用，保持可点给反馈`() {
        for (micOn in listOf(false, true)) {
            for (connected in listOf(false, true)) {
                for (connecting in listOf(false, true)) {
                    val v = callKeyVisual(micOn, connected, connecting)
                    assertTrue(
                        "micOn=$micOn connected=$connected connecting=$connecting",
                        v.enabled,
                    )
                }
            }
        }
    }
}
