package com.zhiqiu.voice.shared.status

import com.zhiqiu.voice.R

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * 通话键「模型 → 控件」落点：fake 记录每个 setter 收到的实参。
 *
 * 为什么需要这层：没有 Robolectric，MainActivity 里对 View 的赋值在 JVM 测不到。
 * 这里少应用任何一条（比如 `enabled` 漏读），对应断言就红 —— 不靠读源码文本。
 */
class CallKeyApplyTest {

    /** 只记录、不断言行为的最小目标；null = 这个 setter 从没被调用过。 */
    private class Fake : CallKeyTarget {
        var enabled: Boolean? = null
        var label: Int? = null
        var glyphRes: Int? = null
        var tintError: Boolean? = null
        var glyphShown: Boolean? = null
        var progress: Boolean? = null
        var circleVisible: Boolean? = null
        var circleActive: Boolean? = null

        override fun setEnabled(enabled: Boolean) { this.enabled = enabled }
        override fun setLabel(resId: Int) { label = resId }
        override fun setGlyph(glyphRes: Int, tintError: Boolean) {
            this.glyphRes = glyphRes
            this.tintError = tintError
        }

        override fun setCircle(visible: Boolean, active: Boolean) {
            circleVisible = visible
            circleActive = active
        }

        override fun showProgress(show: Boolean) { progress = show }
        override fun showGlyph(show: Boolean) { glyphShown = show }
    }

    @Test
    fun `enabled 必须真的落到控件上：模型说不可用，控件就得不可用`() {
        val fake = Fake()
        applyCallKey(
            CallKeyVisual(
                state = CallKeyState.IDLE,
                contentDescriptionRes = R.string.cd_call_off,
                enabled = false,
            ),
            fake,
        )
        assertEquals(false, fake.enabled)
    }

    @Test
    fun `未通话：细描边圆圈 + 12dp 听筒`() {
        val fake = Fake()
        applyCallKey(callKeyVisual(micOn = false, connected = true, connecting = false), fake)
        assertEquals(R.drawable.ic_call, fake.glyphRes)
        assertEquals(false, fake.tintError)
        assertEquals(true, fake.glyphShown)
        assertEquals(true, fake.circleVisible)
        assertEquals(false, fake.circleActive)
        assertEquals(false, fake.progress)
        assertEquals(R.string.cd_call_off, fake.label)
        assertEquals(true, fake.enabled)
    }

    @Test
    fun `建链中：进行中指示顶替听筒，圈底也不出现`() {
        val fake = Fake()
        applyCallKey(callKeyVisual(micOn = false, connected = false, connecting = true), fake)
        assertEquals(true, fake.progress)
        assertEquals(false, fake.glyphShown)
        assertEquals(false, fake.circleVisible)
        assertEquals(false, fake.circleActive)
        assertEquals(R.string.cd_call_connecting, fake.label)
    }

    @Test
    fun `通话中：红色实心圈底 + 白色字形`() {
        val fake = Fake()
        applyCallKey(callKeyVisual(micOn = true, connected = true, connecting = false), fake)
        assertEquals(true, fake.circleVisible)
        assertEquals(true, fake.circleActive)
        assertEquals(R.drawable.ic_call_hangup_32, fake.glyphRes)
        assertEquals(true, fake.tintError)
        assertEquals(true, fake.glyphShown)
        assertEquals(false, fake.progress)
        assertEquals(R.string.cd_call_on, fake.label)
    }

    @Test
    fun `暂停中：与通话中一样红实心挂断，避免被误看成未接通`() {
        val fake = Fake()
        applyCallKey(
            callKeyVisual(micOn = true, connected = true, connecting = false, micAllowed = false),
            fake,
        )
        assertEquals(R.drawable.ic_call_hangup_32, fake.glyphRes)
        assertEquals(true, fake.tintError)
        assertEquals(true, fake.circleVisible)
        assertEquals(true, fake.circleActive)
        assertEquals(true, fake.glyphShown)
        assertEquals(false, fake.progress)
        assertEquals(R.string.cd_call_suspended, fake.label)
    }

    @Test
    fun `模型里每个字段都被真正读取（八个组合逐个核对）`() {
        for (micOn in listOf(false, true)) {
            for (connected in listOf(false, true)) {
                for (connecting in listOf(false, true)) {
                    val v = callKeyVisual(micOn, connected, connecting)
                    val fake = Fake()
                    applyCallKey(v, fake)
                    val tag = "micOn=$micOn connected=$connected connecting=$connecting"
                    assertEquals(tag, v.enabled, fake.enabled)
                    assertEquals(tag, v.contentDescriptionRes, fake.label)
                    val hangup = v.state == CallKeyState.IN_CALL || v.state == CallKeyState.SUSPENDED
                    assertEquals(tag, hangup, fake.circleActive)
                    assertEquals(tag, v.state != CallKeyState.CONNECTING, fake.circleVisible)
                }
            }
        }
    }
}
