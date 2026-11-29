package com.zhiqiu.voice.audio

import android.media.MediaCodec
import android.media.MediaFormat

/**
 * mp3 → PCM16LE 的**有状态**流式解码器（`MediaCodec`）。
 *
 * 为什么不用 `MediaPlayer`/`ExoPlayer`：它们只认「完整文件/URL」，而服务端流式 TTS 是把
 * 一句切成很多片逐帧下发的。MediaCodec 可以逐片喂、持续吐 PCM，**解码器状态跨分片不重置**，
 * 因此不会出现浏览器 `decodeAudioData` 那条路径的「每片一次解码会话 → 边界波形跳变出 click」。
 *
 * 生命周期：**一句一销毁**。收尾时（`last=true`）再多 drain 几轮把尾部 PCM 掏干净，然后 release
 * —— 每句都会自带 ID3 头，重建解码器比处理重复 ID3 稳。
 */
class Mp3Decoder(
    private val onPcm: (ByteArray) -> Unit,
    private val onFormat: (sampleRate: Int, channels: Int) -> Unit,
    private val onError: (String) -> Unit
) {
    private var codec: MediaCodec? = null
    private val info = MediaCodec.BufferInfo()
    private var ptsUs = 0L

    private companion object {
        const val TIMEOUT_US = 20_000L
        const val TAIL_TIMEOUT_US = 60_000L
    }

    private fun ensure(): MediaCodec? {
        codec?.let { return it }
        return try {
            val fmt = MediaFormat.createAudioFormat(MediaFormat.MIMETYPE_AUDIO_MPEG, 44_100, 1)
            val c = MediaCodec.createDecoderByType(MediaFormat.MIMETYPE_AUDIO_MPEG)
            c.configure(fmt, null, null, 0)
            c.start()
            codec = c
            c
        } catch (e: Exception) {
            onError("mp3 解码器创建失败：${e.message}")
            null
        }
    }

    /**
     * 喂一片；`last=true` 表示本句最后一片，喂完收尾并销毁解码器。
     *
     * 整个方法 `@Synchronized`：打断时 `PcmPlayer.stopAll()` 会在 socket 线程调 `release()`，
     * 而写线程可能正卡在 `dequeueOutputBuffer`。两个线程同时动同一个 MediaCodec 会抛
     * `IllegalStateException: Pending dequeue output buffer request`（2026-11-01 实测日志）。
     */
    @Synchronized
    fun feed(data: ByteArray, last: Boolean) {
        val c = ensure() ?: return
        var off = 0
        try {
            while (off < data.size) {
                val idx = c.dequeueInputBuffer(TIMEOUT_US)
                if (idx < 0) continue
                val ib = c.getInputBuffer(idx) ?: continue
                ib.clear()
                val n = minOf(data.size - off, ib.capacity())
                ib.put(data, off, n)
                off += n
                c.queueInputBuffer(idx, 0, n, ptsUs, 0)
                ptsUs += 5_000
                drain(false)
            }
            if (last) {
                queueEos(c)
                drain(true)
                release()
            }
        } catch (e: Exception) {
            onError("mp3 解码失败：${e.javaClass.simpleName}: ${e.message}")
            release()
        }
    }

    /**
     * 句尾先投一个 EOS 空包再 drain：不发 EOS 就 `stop()`，MediaCodec 里往往还挂着
     * 一条「已 dequeue 未 release」的输出请求，stop 时会抛
     * `IllegalStateException: Pending dequeue output buffer request`。
     */
    private fun queueEos(c: MediaCodec) {
        val idx = c.dequeueInputBuffer(TAIL_TIMEOUT_US)
        if (idx < 0) return
        c.getInputBuffer(idx)?.clear()
        c.queueInputBuffer(idx, 0, 0, ptsUs, MediaCodec.BUFFER_FLAG_END_OF_STREAM)
    }

    /** `waitTail=true`：容忍更长的等待，把最后剩下的 PCM 全掏出来（句尾不能丢字）。 */
    @Synchronized
    private fun drain(waitTail: Boolean) {
        val c = codec ?: return
        var idleRounds = 0
        while (true) {
            val idx = c.dequeueOutputBuffer(info, if (waitTail) TAIL_TIMEOUT_US else TIMEOUT_US)
            when {
                idx == MediaCodec.INFO_OUTPUT_FORMAT_CHANGED -> {
                    val f = c.outputFormat
                    onFormat(
                        f.getInteger(MediaFormat.KEY_SAMPLE_RATE),
                        f.getInteger(MediaFormat.KEY_CHANNEL_COUNT)
                    )
                }
                idx == MediaCodec.INFO_TRY_AGAIN_LATER -> {
                    if (waitTail && idleRounds++ < 3) continue else return
                }
                idx >= 0 -> {
                    val ob = c.getOutputBuffer(idx)
                    if (ob != null && info.size > 0) {
                        val bytes = ByteArray(info.size)
                        ob.position(info.offset)
                        ob.limit(info.offset + info.size)
                        ob.get(bytes)
                        ob.clear()
                        onPcm(bytes)
                    }
                    c.releaseOutputBuffer(idx, false)
                    if (info.flags and MediaCodec.BUFFER_FLAG_END_OF_STREAM != 0) return
                }
                else -> return
            }
        }
    }

    @Synchronized
    fun release() {
        codec?.let {
            try {
                it.flush()   // 清掉没取走的 pending 输出，stop 才不会再抛 IllegalStateException
            } catch (_: Exception) {
            }
            try {
                it.stop()
            } catch (_: Exception) {
            }
            try {
                it.release()
            } catch (_: Exception) {
            }
        }
        codec = null
    }
}
