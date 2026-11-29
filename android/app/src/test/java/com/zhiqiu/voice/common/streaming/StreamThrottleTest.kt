package com.zhiqiu.voice.common.streaming

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 节流器契约：合并 / 首片立即 / 帧率上限 / 末尾 flush 不丢字 / clear 丢弃。
 * 这些都是真机上看不出来的边界，只能靠这类纯类测试兜住。
 */
class StreamThrottleTest {

    /** 可控时钟：模拟毫秒流逝，避免测试里真 sleep。 */
    private class FakeClock(var now: Long = 1000L)

    private fun throttle(clock: FakeClock, frameMs: Long = 40L) =
        StreamThrottle(frameMs = frameMs, clock = { clock.now })

    @Test
    fun `首片立即吐，不额外引入首字延迟`() {
        val c = FakeClock()
        val t = throttle(c)
        assertEquals("a", t.push("a"))
        assertEquals(0L, t.delayMs())
    }

    @Test
    fun `帧内多片合并成一帧，且一字不丢`() {
        val c = FakeClock()
        val t = throttle(c)
        val emitted = StringBuilder()

        t.push("a")?.let { emitted.append(it) }          // 首片立即
        c.now += 5; assertNull(t.push("b"))
        c.now += 5; assertNull(t.push("c"))
        assertEquals(30L, t.delayMs())                    // 已过 10ms，还差 30ms

        c.now += 30
        t.flush()?.let { emitted.append(it) }

        assertEquals("abc", emitted.toString())
        assertTrue(!t.hasPending())
        assertNull(t.flush())                             // 再 flush 没有东西，不吐空帧
    }

    @Test
    fun `帧率上限：1ms 来一片跑 1000ms，吐帧数不超过 elapsed div frame`() {
        val c = FakeClock()
        val t = throttle(c)
        val all = StringBuilder()
        var frames = 0

        // 1000 片，每片间隔 1ms，共 999ms 流逝
        repeat(1000) {
            t.push("x")?.let { all.append(it); frames++ }
            c.now += 1
        }
        t.flush()?.let { all.append(it); frames++ }

        // 上限：999ms 至少能吐 999/40 ≈ 24 帧 + 首帧 + 收尾帧，给 1 帧余量
        assertTrue("帧数 $frames 超上限", frames <= 999 / 40 + 2)
        assertTrue("帧数 $frames 过少（节流没生效？）", frames >= 20)
        assertEquals("字被吞了", 1000, all.length)
    }

    @Test
    fun `手动 flush 是末尾兜底，turn 结束不截断`() {
        val c = FakeClock()
        val t = throttle(c)
        val emitted = StringBuilder()

        repeat(5) { t.push("长")?.let { emitted.append(it) } }   // 全部落在同一帧内
        c.now += 1
        t.flush()?.let { emitted.append(it) }

        assertEquals("长长长长长", emitted.toString())
    }

    @Test
    fun `clear 丢弃尾巴，不夹带到下一次`() {
        val c = FakeClock()
        val t = throttle(c)

        assertEquals("旧", t.push("旧"))
        assertNull(t.push("会话残留"))       // 攒在 pending 里
        t.clear()
        assertTrue(!t.hasPending())
        assertNull(t.flush())

        c.now += 100
        assertEquals("新", t.push("新"))      // 新内容立即吐，旧字一个都不许夹带
    }

    @Test
    fun `delayMs 到点就归零，便于调用方不空转`() {
        val c = FakeClock()
        val t = throttle(c, frameMs = 40L)

        t.push("a")
        assertEquals(0L, t.delayMs())        // 刚吐过一帧，无待吐内容
        assertNull(t.push("b"))
        assertEquals(40L, t.delayMs())
        c.now += 40
        assertEquals(0L, t.delayMs())        // 到点，现在就可以吐
        assertEquals("b", t.flush())
    }
}
