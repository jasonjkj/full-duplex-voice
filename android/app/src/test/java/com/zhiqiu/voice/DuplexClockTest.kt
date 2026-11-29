package com.zhiqiu.voice

import com.zhiqiu.voice.protocol.Wire
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 全双工四条纪律（纯判定，不碰 socket / 麦克风 / 播放器）：
 *  1. 握手前除 hello 外任何帧都不许发。
 *  2. 落后的 gen 直接丢；interrupt 只抬高世代。
 *  3. 流式分片没收完、句间空档，都不许报 playback_done。
 *  4. 能量打断要连续够帧；关键词模式客户端自己不打断。
 */
class DuplexClockTest {

    @Test
    fun `握手前只许发 hello`() {
        val c = DuplexClock()
        c.onConnect()
        assertTrue(c.allow(DuplexClock.Outbound.HELLO))
        for (kind in listOf(
            DuplexClock.Outbound.PING,
            DuplexClock.Outbound.PLAYBACK_DONE,
            DuplexClock.Outbound.BARGE_IN,
            DuplexClock.Outbound.MIC,
            DuplexClock.Outbound.TEXT,
            DuplexClock.Outbound.FLUSH,
            DuplexClock.Outbound.RESET
        )) {
            assertFalse("$kind 抢在 hello 前面", c.allow(kind))
        }
    }

    @Test
    fun `hello 没发出去仍然封口`() {
        val c = DuplexClock()
        c.onConnect()
        c.onHelloSent(ok = false)
        assertFalse(c.allow(DuplexClock.Outbound.PING))
        assertFalse(c.allow(DuplexClock.Outbound.MIC))
    }

    @Test
    fun `hello 发出去之后控制帧和麦克风才放行`() {
        val c = DuplexClock()
        c.onConnect()
        c.onHelloSent(ok = true)
        assertTrue(c.allow(DuplexClock.Outbound.PING))
        assertTrue(c.allow(DuplexClock.Outbound.PLAYBACK_DONE))
        assertTrue(c.allow(DuplexClock.Outbound.BARGE_IN))
        assertTrue(c.allow(DuplexClock.Outbound.MIC))
        assertTrue(c.allow(DuplexClock.Outbound.TEXT))
        assertTrue(c.allow(DuplexClock.Outbound.FLUSH))
        assertTrue(c.allow(DuplexClock.Outbound.RESET))
    }

    @Test
    fun `链路断开后再次封口`() {
        val c = DuplexClock()
        c.onConnect()
        c.onHelloSent(true)
        c.onLinkDown()
        assertFalse(c.allow(DuplexClock.Outbound.PING))
        assertFalse(c.allow(DuplexClock.Outbound.MIC))
        assertFalse(c.allow(DuplexClock.Outbound.PLAYBACK_DONE))
    }

    @Test
    fun `落后的世代直接丢且不取消待报的播完`() {
        val c = DuplexClock()
        c.onConnect()
        c.onInterrupt(2)
        val d = c.onAudio(gen = 1, sentence = 0, last = true)
        assertFalse(d.accept)
        assertFalse(d.cancelPendingDone)
    }

    @Test
    fun `当前世代的音频收下并取消句间待报`() {
        val c = DuplexClock()
        c.onConnect()
        c.onInterrupt(2)
        val d = c.onAudio(gen = 2, sentence = 0, last = true)
        assertTrue(d.accept)
        assertTrue(d.cancelPendingDone)
        assertTrue(d.wholeSentence)
        assertEquals(2, c.currentGen)
    }

    @Test
    fun `重连把世代清零否则新会话全被丢掉`() {
        val c = DuplexClock()
        c.onConnect()
        c.onInterrupt(4)
        c.onConnect()
        val d = c.onAudio(gen = 0, sentence = 0, last = true)
        assertTrue("重连后 gen 仍停在上一代，新会话音频会被整段丢弃", d.accept)
        assertEquals(0, c.currentGen)
    }

    @Test
    fun `打断只抬高世代不回退`() {
        val c = DuplexClock()
        c.onConnect()
        c.onInterrupt(3)
        c.onInterrupt(1)
        assertEquals(3, c.currentGen)
        c.onDone(5)
        assertEquals(5, c.currentGen)
        c.onDone(null)
        assertEquals(5, c.currentGen)
    }

    @Test
    fun `旧帧不打乱当前句的分片计数`() {
        val c = DuplexClock()
        c.onConnect()
        c.onInterrupt(1)
        c.onAudio(gen = 1, sentence = 0, last = false)
        val stale = c.onAudio(gen = 0, sentence = 0, last = true)
        assertFalse(stale.accept)
        val end = c.onAudio(gen = 1, sentence = 0, last = true)
        assertFalse("第二片不该被算成整句", end.wholeSentence)
        assertFalse(end.stillReceiving)
    }

    @Test
    fun `流式分片没收完不许回报播完`() {
        val c = DuplexClock()
        c.onConnect()
        c.onHelloSent(true)
        val mid = c.onAudio(gen = 0, sentence = 0, last = false)
        assertTrue(mid.stillReceiving)
        assertFalse(mid.wholeSentence)
        assertFalse(c.allowPlaybackDone(userClosed = false))
        val end = c.onAudio(gen = 0, sentence = 0, last = true)
        assertFalse(end.stillReceiving)
        assertFalse(end.wholeSentence)
        assertTrue(c.allowPlaybackDone(userClosed = false))
    }

    @Test
    fun `一句一片才算整句`() {
        val c = DuplexClock()
        c.onConnect()
        val d = c.onAudio(gen = 0, sentence = 0, last = true)
        assertTrue(d.wholeSentence)
        assertFalse(d.stillReceiving)
    }

    @Test
    fun `句间新音频取消上一句的播完待报`() {
        val c = DuplexClock()
        c.onConnect()
        assertEquals(Wire.PLAYBACK_DONE_DEBOUNCE_MS, c.queueDrainedDelayMs())
        val first = c.onAudio(gen = 0, sentence = 0, last = true)
        assertTrue(first.cancelPendingDone)
        val next = c.onAudio(gen = 0, sentence = 1, last = true)
        assertTrue("第 2 句到来前必须作废第 1 句的播完待报", next.cancelPendingDone)
        assertTrue(next.wholeSentence)
    }

    @Test
    fun `握手没了或用户已断开就不回报播完`() {
        val c = DuplexClock()
        c.onConnect()
        c.onAudio(gen = 0, sentence = 0, last = true)
        assertFalse(c.allowPlaybackDone(userClosed = false))
        c.onHelloSent(true)
        assertFalse(c.allowPlaybackDone(userClosed = true))
        assertTrue(c.allowPlaybackDone(userClosed = false))
        c.onLinkDown()
        assertFalse(c.allowPlaybackDone(userClosed = false))
    }

    @Test
    fun `关键词模式客户端不因音量打断`() {
        val c = DuplexClock()
        c.onConnect()
        c.onReady(bargeMode = "keyword", bargeInRms = 0.02f, turnFinal = null)
        repeat(10) {
            assertFalse(c.onMicLevel(1f).fire)
        }
    }

    @Test
    fun `能量模式要连续够帧才打断`() {
        val c = DuplexClock()
        c.onConnect()
        c.onReady(bargeMode = "energy", bargeInRms = 0.05f, turnFinal = null)
        assertFalse(c.onMicLevel(0.05f).fire)
        assertFalse(c.onMicLevel(0.2f).fire)
        assertTrue(c.onMicLevel(0.2f).fire)
        assertFalse("打断触发后连续计数要清零", c.onMicLevel(0.2f).fire)
        assertFalse(c.onMicLevel(0.2f).fire)
        assertTrue(c.onMicLevel(0.2f).fire)
    }

    @Test
    fun `中间掉一帧就把连续计数清掉`() {
        val c = DuplexClock()
        c.onConnect()
        c.onReady(bargeMode = "energy", bargeInRms = 0.05f, turnFinal = null)
        c.onMicLevel(0.2f)
        c.onMicLevel(0.2f)
        assertFalse(c.onMicLevel(0.049f).fire)
        assertFalse(c.onMicLevel(0.2f).fire)
        assertFalse(c.onMicLevel(0.2f).fire)
        assertTrue(c.onMicLevel(0.2f).fire)
    }

    @Test
    fun `ready 没带打断字段就沿用上一轮`() {
        val c = DuplexClock()
        c.onConnect()
        c.onReady(bargeMode = "energy", bargeInRms = 0.05f, turnFinal = null)
        c.onReady(bargeMode = null, bargeInRms = null, turnFinal = null)
        assertFalse(c.onMicLevel(0.2f).fire)
        assertFalse(c.onMicLevel(0.2f).fire)
        assertTrue(c.onMicLevel(0.2f).fire)
    }

    // ------------------------------------------- 事件合流（2026-11-08：turn_final 晚到必须补报）
    private fun readyTurnFinal(): DuplexClock {
        val c = DuplexClock()
        c.onConnect()
        c.onHelloSent(true)
        c.onReady(bargeMode = null, bargeInRms = null, turnFinal = true)
        return c
    }

    @Test
    fun `turn_final 晚于排空到达仍补报一次`() {
        val c = readyTurnFinal()
        c.onAudio(gen = 0, sentence = 0, last = true)
        assertFalse("turn_final 没到，排空不能算播完", c.onQueueDrained())
        assertTrue("turn_final 到达后两条件齐，必须补报", c.onTurnFinal(0))
    }

    @Test
    fun `turn_final 早于排空时由排空放行`() {
        val c = readyTurnFinal()
        c.onAudio(gen = 0, sentence = 0, last = true)
        assertFalse("队列还没排空，不许报", c.onTurnFinal(0))
        assertTrue(c.onQueueDrained())
    }

    @Test
    fun `上报清掉排空标记且新音频重新置位`() {
        val c = readyTurnFinal()
        c.onAudio(gen = 0, sentence = 0, last = true)
        c.onTurnFinal(0)
        assertTrue(c.onQueueDrained())
        c.markPlaybackDoneSent()
        assertFalse("没有新事件不得重复报", c.onTurnFinal(0))
        c.onAudio(gen = 0, sentence = 1, last = true)
        assertFalse("新音频到达即队列不再排空", c.onTurnFinal(0))
        assertTrue("这一句播完必须还能报", c.onQueueDrained())
    }

    @Test
    fun `分片在途时两个事件都不放行`() {
        val c = readyTurnFinal()
        c.onAudio(gen = 0, sentence = 0, last = false)
        c.onTurnFinal(0)
        assertFalse("分片没收完，排空是假象", c.onQueueDrained())
        c.onAudio(gen = 0, sentence = 0, last = true)
        assertTrue(c.onQueueDrained())
    }

    @Test
    fun `打断后旧的排空标记作废`() {
        val c = readyTurnFinal()
        c.onAudio(gen = 0, sentence = 0, last = true)
        assertFalse(c.onQueueDrained())      // 只有排空，turn_final 还没到
        assertTrue(c.onTurnFinal(0))         // 两条件齐
        c.onInterrupt(1)
        assertFalse("新一轮还没排空，不许沿用上一轮的事件", c.onTurnFinal(1))
    }

    @Test
    fun `排空去抖收紧到 100ms`() {
        assertEquals(100L, DuplexClock().queueDrainedDelayMs())
    }

    @Test
    fun `上报后同世代下一轮的排空不得提前放行`() {
        // 评审 Important 4：同一 gen 会连续跑多轮，上一轮的 finalGen 必须在上报时清掉，
        // 否则下一轮「排空但 turn_final 未到」会被旧定界放行 → 提前收尾打断在途 turn。
        val c = readyTurnFinal()
        c.onAudio(gen = 0, sentence = 0, last = true)
        assertFalse(c.onTurnFinal(0))                    // 还没排空
        assertTrue(c.onQueueDrained())                   // 排空 + 本轮定界齐 → 报一次
        c.markPlaybackDoneSent()
        c.onAudio(gen = 0, sentence = 0, last = true)   // 第二轮：音频到了
        assertFalse("上一轮的 turn_final 不得给这一轮放行", c.onQueueDrained())
        assertTrue("本轮 turn_final 到达后才放行", c.onTurnFinal(0))
    }
}
