package com.zhiqiu.voice.common.backoff

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 重连节奏守卫：**指数退避、连续 10 次到顶就停**（2026-11-19 改回上限）。
 *
 * 演进：2026-11-01 永不放弃 → 2026-11-08 上午加「10 次上限」→ 当日下午撤回上限（D12）→
 * 2026-11-19 恢复上限：局域网用户出门断网时，无限重连 30s 一次空转耗电；
 * 「Wi-Fi 一断就能自愈」改由 `VoiceEngine.retryNow()`（网络恢复/回前台）在熄火后重新拉起，
 * 不再依赖「永不熄灭」。
 */
class ReconnectPolicyTest {

    @Test
    fun backoffGrowsThenCaps() {
        val p = ReconnectPolicy()
        val delays = (1..8).map { p.nextDelayMs() }
        assertEquals(
            listOf(1_000L, 2_000L, 4_000L, 8_000L, 16_000L, 30_000L, 30_000L, 30_000L),
            delays
        )
        assertEquals(8, p.attempts)
    }

    @Test
    fun stopsAfterMaxAttempts() {
        val p = ReconnectPolicy()
        repeat(ReconnectPolicy.MAX_ATTEMPTS) { p.nextDelayMs() }
        assertEquals(ReconnectPolicy.MAX_ATTEMPTS, p.attempts)
        assertTrue(p.exhausted)
        assertNull("到顶后不再排下次", p.nextDelayMs())
        assertEquals("拒绝排程不得继续加计数", ReconnectPolicy.MAX_ATTEMPTS, p.attempts)
    }

    @Test
    fun manualReconnectResetsRhythmAndCap() {
        val p = ReconnectPolicy()
        repeat(ReconnectPolicy.MAX_ATTEMPTS) { p.nextDelayMs() }
        assertTrue(p.exhausted)
        p.reset()
        assertEquals(0, p.attempts)
        assertEquals(1_000L, p.nextDelayMs())
    }

    @Test
    fun attemptsNeverOverflowShift() {
        val p = ReconnectPolicy(maxAttempts = 100)
        repeat(80) { p.nextDelayMs() }      // 远超 1 shl 的位数，仍不得溢出成负数
        assertTrue(p.attempts == 80)
        assertEquals(30_000L, p.nextDelayMs())
    }
}
