package com.zhiqiu.voice

import com.zhiqiu.voice.audio.FocusAction
import com.zhiqiu.voice.audio.FocusPolicy
import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * 焦点处置判定（D11）：一个提示音不许再造出「暂停整通电话」，更不许挂断。
 *
 * 注：`AudioManager.AUDIOFOCUS_*` 在 JVM 单测的 mockable android.jar 里不可引用，
 * 这里按平台常量值直写（GAIN=1 / LOSS=-1 / LOSS_TRANSIENT=-2 / CAN_DUCK=-3）。
 */
class FocusPolicyTest {

    private val gain = 1
    private val loss = -1
    private val lossTransient = -2
    private val canDuck = -3

    @Test
    fun `导航或通知压音量只 duck 不暂停`() {
        assertEquals(FocusAction.DUCK, FocusPolicy.forChange(canDuck))
    }

    @Test
    fun `临时丢失与永久丢失都只暂停`() {
        assertEquals(FocusAction.PAUSE, FocusPolicy.forChange(lossTransient))
        assertEquals(FocusAction.PAUSE, FocusPolicy.forChange(loss))
    }

    @Test
    fun `拿回焦点恢复音量与暂停`() {
        assertEquals(FocusAction.RESUME, FocusPolicy.forChange(gain))
    }

    @Test
    fun `未知信号不改变任何状态`() {
        assertEquals(FocusAction.IGNORE, FocusPolicy.forChange(0))
        assertEquals(FocusAction.IGNORE, FocusPolicy.forChange(-99))
    }

    @Test
    fun `duck 音量是 50 百分比`() {
        assertEquals(0.5f, FocusPolicy.DUCK_VOLUME)
    }
}
