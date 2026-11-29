package com.zhiqiu.voice.common.streaming

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * 流式帧调度决策：把 MainActivity 里「这帧现在画 / 等多久 / 什么都不做」以及
 * 「收尾时尾巴吐完还是丢掉」的判断钉成现状（R2 抽取前先写，等价性靠这组用例兜住）。
 *
 * 契约来源是 MainActivity 搬码前的调用顺序：
 *  - `push()` 返回非空 → 立刻画；
 *  - 返回 null → 安排一次延时 flush，延时 = `delayMs().coerceAtLeast(1)`；
 *  - `flush()` 返回 null → 什么都不做（不吐空帧）；
 *  - 收尾时归属会话仍是当前会话 → 吐完；否则 → 整帧丢弃。
 */
class StreamFramePolicyTest {

    // ------------------------------------------------- push 之后的决策

    @Test
    fun `push 拿到可画帧就立刻画`() {
        assertEquals(FrameAction.Draw("hello"), frameAfterPush("hello", 0L))
    }

    @Test
    fun `有可画帧时不再看剩余延时`() {
        assertEquals(FrameAction.Draw("x"), frameAfterPush("x", 999L))
    }

    @Test
    fun `push 没到帧点就按剩余毫秒等`() {
        assertEquals(FrameAction.Wait(30L), frameAfterPush(null, 30L))
    }

    @Test
    fun `剩余延时为零也要至少等 1ms，不许空转重排`() {
        assertEquals(FrameAction.Wait(1L), frameAfterPush(null, 0L))
    }

    @Test
    fun `剩余延时为负同样夹到 1ms`() {
        assertEquals(FrameAction.Wait(1L), frameAfterPush(null, -5L))
    }

    // ------------------------------------------------- flush 之后的决策

    @Test
    fun `flush 没取出内容就什么都不做`() {
        assertEquals(FrameAction.Idle, frameAfterFlush(null))
    }

    @Test
    fun `flush 取出空串也不画（不吐空帧）`() {
        assertEquals(FrameAction.Idle, frameAfterFlush(""))
    }

    @Test
    fun `flush 取出尾巴就画`() {
        assertEquals(FrameAction.Draw("尾巴"), frameAfterFlush("尾巴"))
    }

    // ------------------------------------------------- 收尾归属决策

    @Test
    fun `归属会话没变就吐完尾帧`() {
        assertEquals(StreamDisposition.FLUSH, streamDisposition("c1", "c1"))
    }

    @Test
    fun `还没归属任何会话就整帧丢弃`() {
        assertEquals(StreamDisposition.DROP, streamDisposition(null, "c1"))
    }

    @Test
    fun `已经切到别的会话就整帧丢弃，绝不跨会话吐字`() {
        assertEquals(StreamDisposition.DROP, streamDisposition("c1", "c2"))
    }
}
