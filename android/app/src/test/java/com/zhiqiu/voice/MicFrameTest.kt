package com.zhiqiu.voice

import com.zhiqiu.voice.audio.MicFramer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 上行拼帧（2026-11-08，条目 10）：`AudioRecord.read` 的短读不能丢，
 * 必须攒成固定帧；停采时残尾补零成最后一帧。
 */
class MicFrameTest {

    @Test
    fun `短读攒帧：不足一帧不发，跨调用拼成整帧`() {
        val f = MicFramer(640)
        assertTrue("300 字节不足一帧，不许发", f.push(ByteArray(300) { 1 }, 300).isEmpty())
        val out = f.push(ByteArray(400) { 2 }, 400)
        assertEquals(1, out.size)
        assertEquals(640, out[0].size)
        assertEquals(1.toByte(), out[0][0])
        assertEquals(1.toByte(), out[0][299])
        assertEquals(2.toByte(), out[0][300])
        assertEquals(2.toByte(), out[0][639])
    }

    @Test
    fun `一次读到多帧时全部吐出残尾留到 drain`() {
        val f = MicFramer(640)
        val out = f.push(ByteArray(1000) { 7 }, 1000)
        assertEquals(1, out.size)
        assertEquals(640, out[0].size)
        val rest = f.drain()!!
        assertEquals(640, rest.size)          // 残尾补零成一整帧，不发短帧
        assertEquals(7.toByte(), rest[0])
        assertEquals(7.toByte(), rest[359])
        assertEquals(0.toByte(), rest[360])   // 360 字节之后是补的零
        assertNull("只补一次", f.drain())
    }

    @Test
    fun `正好整帧时 drain 不发帧`() {
        val f = MicFramer(640)
        assertEquals(1, f.push(ByteArray(640) { 3 }, 640).size)
        assertNull(f.drain())
    }
}
