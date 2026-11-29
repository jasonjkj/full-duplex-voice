package com.zhiqiu.voice.audio

import android.media.MediaDataSource

/**
 * 内存里的整段音频 → `MediaPlayer` 数据源（API 23+，免写临时文件）。
 *
 * 为什么需要：`MediaPlayer` 只认「文件路径 / URI / FileDescriptor / MediaDataSource」，
 * 而服务端下发的是二进制帧里的整句 mp3 字节。用 `MediaDataSource` 把字节直接喂给
 * 系统播放器，既不用落盘，也绕开了 `MediaCodec` 手工喂分片那条脆弱路径。
 */
class ByteArrayMediaSource(private val data: ByteArray) : MediaDataSource() {

    override fun readAt(position: Long, buffer: ByteArray?, offset: Int, size: Int): Int {
        if (buffer == null) return -1
        if (position < 0 || position >= data.size) return -1
        if (size <= 0) return 0
        val n = minOf(size.toLong(), data.size.toLong() - position).toInt()
        System.arraycopy(data, position.toInt(), buffer, offset, n)
        return n
    }

    override fun getSize(): Long = data.size.toLong()

    override fun close() = Unit
}
