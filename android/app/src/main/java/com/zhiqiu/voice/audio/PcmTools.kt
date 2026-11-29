package com.zhiqiu.voice.audio

/**
 * PCM 工具：文件音频（mp3 等）→ 16k 单声道 s16le 上行帧。
 * 纯 Kotlin 数学部分无 Android 依赖（重采样可 JVM 单测）。
 */
object PcmTools {

    const val TARGET_RATE = 16_000

    /**
     * 任意 (rate, channels) 的 s16le → 16k 单声道 s16le。
     * 线性插值 + 多声道平均；**绝不抛**，坏数据给空数组让上层放弃这一次发送。
     */
    fun resampleToMono16k(pcm: ByteArray, rate: Int, channels: Int): ByteArray {
        if (rate <= 0 || channels <= 0 || pcm.size < 2) return ByteArray(0)
        val ch = channels.coerceAtMost(2)
        val srcFrames = pcm.size / 2 / ch
        if (srcFrames <= 0) return ByteArray(0)
        val dstFrames = srcFrames.toLong() * TARGET_RATE / rate
        if (dstFrames <= 0 || dstFrames > Int.MAX_VALUE / 2) return ByteArray(0)
        val out = ByteArray((dstFrames * 2).toInt())
        val step = rate.toDouble() / TARGET_RATE

        fun sample(frame: Int, c: Int): Double {
            val idx = frame * ch + c
            if (idx * 2 + 1 >= pcm.size) return 0.0
            val lo = ((pcm[idx * 2].toInt() and 0xff) or (pcm[idx * 2 + 1].toInt() shl 8)).toShort()
            return lo.toDouble()
        }

        for (i in 0 until dstFrames.toInt()) {
            val pos = i * step
            val i0 = pos.toInt().coerceAtMost(srcFrames - 1)
            val i1 = (i0 + 1).coerceAtMost(srcFrames - 1)
            val frac = pos - i0
            var acc = 0.0
            for (c in 0 until ch) {
                acc += sample(i0, c) * (1 - frac) + sample(i1, c) * frac
            }
            val v = (acc / ch).toInt().coerceIn(Short.MIN_VALUE.toInt(), Short.MAX_VALUE.toInt())
            out[i * 2] = (v and 0xff).toByte()
            out[i * 2 + 1] = ((v shr 8) and 0xff).toByte()
        }
        return out
    }

    /**
     * mp3 字节流 → 16k mono s16le。解码**一文件一解码器**（与流式 TTS 的「一句一销毁」同纪律）。
     * 走 [Mp3Decoder]（MediaCodec，Android 依赖），所以这个函数只能在设备上跑。
     */
    fun decodeMp3ToMono16k(mp3: ByteArray, onError: (String) -> Unit): ByteArray? {
        var rate = 44_100
        var channels = 1
        val chunks = ArrayList<ByteArray>()
        val dec = Mp3Decoder(
            onPcm = { chunks.add(it) },
            onFormat = { r, c -> rate = r; channels = c },
            onError = onError
        )
        return try {
            // 大文件分片喂：MediaCodec 输入缓冲有限，一次塞几十 MB 会把 input buffer 撑爆
            var off = 0
            while (off < mp3.size) {
                val n = minOf(16 * 1024, mp3.size - off)
                dec.feed(mp3.copyOfRange(off, off + n), last = false)
                off += n
            }
            dec.feed(ByteArray(0), last = true)
            val raw = merge(chunks)
            resampleToMono16k(raw, rate, channels)
        } catch (e: Exception) {
            onError("音频解码失败：${e.message}")
            null
        } finally {
            dec.release()
        }
    }

    private fun merge(chunks: List<ByteArray>): ByteArray {
        val total = chunks.sumOf { it.size }
        val out = ByteArray(total)
        var off = 0
        chunks.forEach {
            System.arraycopy(it, 0, out, off, it.size)
            off += it.size
        }
        return out
    }
}
