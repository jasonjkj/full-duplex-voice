package com.zhiqiu.voice.protocol

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 协议层的 JVM 单测（无任何 Android 依赖，`./gradlew :app:test` 直接跑）。
 *
 * 这里的每一条断言都对应 spec §五 里一条「错了就会出听感问题」的约定：
 * 帧长/大端头、last 缺省值、pcm mime 解析、坏帧不抛。
 */
class WireTest {

    // ------------------------------------------------------------------ helpers

    /** 按 spec 拼一个下行二进制帧：u32 大端 header_len + JSON 头 + payload。 */
    private fun frame(headerJson: String, payload: ByteArray = ByteArray(0)): ByteArray {
        val h = headerJson.toByteArray(Charsets.UTF_8)
        val out = ByteArray(4 + h.size + payload.size)
        out[0] = (h.size ushr 24).toByte()
        out[1] = (h.size ushr 16).toByte()
        out[2] = (h.size ushr 8).toByte()
        out[3] = h.size.toByte()
        System.arraycopy(h, 0, out, 4, h.size)
        System.arraycopy(payload, 0, out, 4 + h.size, payload.size)
        return out
    }

    // ------------------------------------------------------------------ 下行帧

    @Test
    fun parseAudioFrame_happyPath() {
        val payload = byteArrayOf(1, 2, 3, 4, 5)
        val f = Wire.parseAudioFrame(
            frame(
                """{"type":"audio","gen":3,"seq":7,"sentence":1,"mime":"audio/pcm;rate=24000;bits=16;ch=1","last":false}""",
                payload
            )
        )
        check(f != null) { "应解析成功" }
        assertEquals(3, f.gen)
        assertEquals(7, f.seq)
        assertEquals(1, f.sentence)
        assertEquals("audio/pcm;rate=24000;bits=16;ch=1", f.mime)
        assertEquals(false, f.last)
        assertTrue(f.payload.contentEquals(payload))
    }

    /** `last` 缺省 = 整句（服务端兼容旧客户端时可能不带这个字段）。 */
    @Test
    fun parseAudioFrame_lastDefaultsTrue() {
        val f = Wire.parseAudioFrame(frame("""{"type":"audio","gen":1}"""))
        check(f != null)
        assertEquals(true, f.last)
    }

    @Test
    fun parseAudioFrame_rejectsGarbage() {
        assertNull("长度不足 4 字节", Wire.parseAudioFrame(byteArrayOf(1, 2)))
        assertNull("声明的头长超过实际长度", Wire.parseAudioFrame(byteArrayOf(0, 0, 1, 0, '{'.code.toByte())))
        assertNull("头不是合法 JSON", Wire.parseAudioFrame(frame("not-json")))
        assertNull("type 不是 audio", Wire.parseAudioFrame(frame("""{"type":"session.state","v":"idle"}""")))
        assertNull("图片帧不走音频播放", Wire.parseAudioFrame(frame("""{"type":"image","gen":1}""")))
    }

    @Test
    fun parseFrame_imageAndVideoReassemble() {
        val a = frame("""{"type":"image","gen":2,"seq":9,"mime":"image/jpeg","name":"0.jpg","part":0,"last":false}""",
            byteArrayOf(1, 2))
        val b = frame("""{"type":"image","gen":2,"seq":9,"mime":"image/jpeg","name":"0.jpg","part":1,"last":true}""",
            byteArrayOf(3, 4))
        val rx = MediaAssembler()
        assertNull(rx.push(Wire.parseFrame(a)!!))
        val done = rx.push(Wire.parseFrame(b)!!)
        check(done != null)
        assertEquals("image", done.kind)
        assertEquals("image/jpeg", done.mime)
        assertEquals("0.jpg", done.name)
        assertTrue(done.bytes.contentEquals(byteArrayOf(1, 2, 3, 4)))

        val video = Wire.parseFrame(frame("""{"type":"video","gen":1,"seq":1,"mime":"video/mp4","name":"a.mp4","last":true}""",
            byteArrayOf(9)))
        check(video != null)
        assertEquals("video", video.type)
        val one = MediaAssembler().push(video)
        check(one != null)
        assertTrue(one.bytes.contentEquals(byteArrayOf(9)))
    }

    /** 分片传到一半收到 `media_abort`：已收分片立刻丢弃，任何后续分片都拼不出半成品。 */
    @Test
    fun mediaAbort_dropsHalfBucket_noOutput() {
        val rx = MediaAssembler()
        assertNull(rx.push(Wire.parseFrame(mediaPart(gen = 2, seq = 9, part = 0, last = false))!!))
        assertEquals("半截桶应在途", 1, rx.size)

        assertTrue("abort 应命中在途桶", rx.abort(2, 9))
        assertEquals("abort 后缓存必须清空", 0, rx.size)
        assertEquals("重复 abort 不应再命中", false, rx.abort(2, 9))

        // 迟到的末片：旧分片已被丢掉，只剩 part=1 永远凑不齐 → 不产出
        assertNull("abort 后不得拼出半张图", rx.push(Wire.parseFrame(
            mediaPart(gen = 2, seq = 9, part = 1, last = true))!!))
    }

    /** abort 只作废 `gen:seq` 那一组，别的组照常拼（协议没有「全部中止」语义）。 */
    @Test
    fun mediaAbort_onlyAffectsTargetGroup() {
        val rx = MediaAssembler()
        rx.push(Wire.parseFrame(mediaPart(gen = 1, seq = 1, part = 0, last = false))!!)
        rx.push(Wire.parseFrame(mediaPart(gen = 1, seq = 2, part = 0, last = false))!!)
        assertEquals(2, rx.size)

        assertTrue(rx.abort(1, 1))
        assertEquals(1, rx.size)
        val done = rx.push(Wire.parseFrame(mediaPart(gen = 1, seq = 2, part = 1, last = true))!!)
        check(done != null) { "未被 abort 的组应正常拼齐" }
        assertTrue(done.bytes.contentEquals(byteArrayOf(1, 2, 3, 4)))
    }

    /** 超过 TTL 仍未收到 `last`：桶被回收，残片不会永久占内存。 */
    @Test
    fun mediaTtl_dropsIncompleteBucket() {
        var now = 1_000L
        val rx = MediaAssembler(ttlMs = MediaAssembler.DEFAULT_TTL_MS, now = { now })
        assertNull(rx.push(Wire.parseFrame(mediaPart(gen = 3, seq = 4, part = 0, last = false))!!))

        now += MediaAssembler.DEFAULT_TTL_MS - 1
        assertEquals("TTL 未到不回收", 0, rx.sweep())
        assertEquals(1, rx.size)

        now += 1
        assertEquals("TTL 到点应清掉 1 个桶", 1, rx.sweep())
        assertEquals(0, rx.size)

        // 超时后末片才到：旧半截已回收，不得拼出「看起来完整」的半张图
        assertNull(rx.push(Wire.parseFrame(mediaPart(gen = 3, seq = 4, part = 1, last = true))!!))
    }

    /** 正常收齐（TTL 内）不受影响；push 顺带清扫也不误伤新鲜桶。 */
    @Test
    fun mediaWithinTtl_reassemblesNormally() {
        var now = 0L
        val rx = MediaAssembler(ttlMs = 8_000L, now = { now })
        assertNull(rx.push(Wire.parseFrame(mediaPart(gen = 5, seq = 6, part = 0, last = false))!!))
        now += 2_000
        val done = rx.push(Wire.parseFrame(mediaPart(gen = 5, seq = 6, part = 1, last = true))!!)
        check(done != null) { "TTL 内应正常拼齐" }
        assertTrue(done.bytes.contentEquals(byteArrayOf(1, 2, 3, 4)))
        assertEquals("拼齐后桶应释放", 0, rx.size)
    }

    /** 一片 image 分片：part=0 带 {1,2}，其余带 {3,4}，便于断言拼装顺序。 */
    private fun mediaPart(gen: Int, seq: Int, part: Int, last: Boolean): ByteArray =
        frame(
            """{"type":"image","gen":$gen,"seq":$seq,"mime":"image/jpeg","name":"0.jpg",""" +
                """"part":$part,"last":$last}""",
            if (part == 0) byteArrayOf(1, 2) else byteArrayOf(3, 4)
        )

    /** 坏帧必须返回 null 而不是抛——一帧脏数据不能掀掉整条连接。 */
    @Test
    fun parseAudioFrame_neverThrows() {
        val junk = listOf(
            ByteArray(0),
            byteArrayOf(-1, -1, -1, -1),
            byteArrayOf(0, 0, 0, 40, '{'.code.toByte()),
            frame("""{"type":"audio","gen":"NaN"}""")
        )
        for (b in junk) {
            try {
                Wire.parseAudioFrame(b)
            } catch (e: Throwable) {
                throw AssertionError("parseAudioFrame 抛了异常：${e.message}")
            }
        }
    }

    // ------------------------------------------------------------------ mime

    @Test
    fun parsePcmMime_parsesParams() {
        val f = Wire.parsePcmMime("audio/pcm;rate=24000;bits=16;ch=1")
        check(f != null)
        assertEquals(24000, f.rate)
        assertEquals(16, f.bits)
        assertEquals(1, f.channels)
        assertTrue(f.isSupported())
    }

    @Test
    fun parsePcmMime_defaultsAndNonPcm() {
        val d = Wire.parsePcmMime("audio/pcm")
        check(d != null)
        assertEquals(24000, d.rate)
        assertEquals(16, d.bits)
        assertEquals(1, d.channels)

        assertNull("mp3 不是 pcm", Wire.parsePcmMime("audio/mpeg"))
        assertNull(Wire.parsePcmMime(""))
    }

    @Test
    fun pcmFormat_rejectsUnsupported() {
        assertFalse_(PcmFormat(24000, 8, 1).isSupported(), "8bit 不支持")
        assertFalse_(PcmFormat(24000, 16, 6).isSupported(), "6 声道不支持")
        assertTrue(PcmFormat(24000, 16, 2).isSupported())
    }

    // ------------------------------------------------------------------ RMS

    @Test
    fun rmsOf_silenceIsZero() {
        assertEquals(0f, Wire.rmsOf(ByteArray(640)), 0f)
        assertEquals(0f, Wire.rmsOf(ByteArray(0)), 0f)
    }

    /** 恒定直流 16384（半量程）→ RMS = 0.5 */
    @Test
    fun rmsOf_halfScale() {
        val buf = ByteArray(200)
        for (i in buf.indices step 2) {
            val v: Short = 16384
            buf[i] = (v.toInt() and 0xff).toByte()
            buf[i + 1] = ((v.toInt() ushr 8) and 0xff).toByte()
        }
        assertEquals(0.5f, Wire.rmsOf(buf), 0.001f)
    }

    /** 负峰值 -32768 → RMS = 1.0（小端 + 有符号解析正确） */
    @Test
    fun rmsOf_fullScaleNegative() {
        val buf = ByteArray(200)
        for (i in buf.indices step 2) {
            val v: Short = -32768
            buf[i] = (v.toInt() and 0xff).toByte()
            buf[i + 1] = ((v.toInt() ushr 8) and 0xff).toByte()
        }
        assertEquals(1.0f, Wire.rmsOf(buf), 0.001f)
    }

    @Test
    fun rmsOf_honoursLen() {
        val buf = ByteArray(640)
        for (i in buf.indices step 2) {
            val v: Short = 16384
            buf[i] = (v.toInt() and 0xff).toByte()
            buf[i + 1] = ((v.toInt() ushr 8) and 0xff).toByte()
        }
        // 只算前 320 字节，结果与全长一致（数据均匀）
        assertEquals(0.5f, Wire.rmsOf(buf, 320), 0.001f)
    }

    // ------------------------------------------------------------------ 常量

    @Test
    fun frameConstantsMatchSpec() {
        assertEquals(16000, Wire.TARGET_RATE)
        assertEquals(320, Wire.FRAME_SAMPLES)
        assertEquals(640, Wire.FRAME_BYTES)   // 20ms @16k mono s16le
        assertEquals(3, Wire.BARGE_NEED_FRAMES)
        assertEquals(4401, Wire.WS_CLOSE_UNAUTHORIZED)
    }

    private fun assertFalse_(actual: Boolean, msg: String) {
        org.junit.Assert.assertFalse(msg, actual)
    }
}
