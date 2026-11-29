package com.zhiqiu.voice.audio

/**
 * 上行拼帧：`AudioRecord.read` 允许短读（返回值 < 请求帧长），旧实现把 `n < frameBytes`
 * 的尾巴直接丢掉 —— 长跑下每丢一次就在音频时间轴上挖一个洞，表现为丢字头。
 *
 * 这里把任意长度字节攒成**固定帧长**：凑满即吐整帧，停采时 `drain()` 把残尾补零成一帧。
 */
internal class MicFramer(private val frameBytes: Int) {

    private var buf = ByteArray(0)

    /** 追加 [n] 字节，返回本次凑满的所有整帧（可能 0 帧）。 */
    fun push(src: ByteArray, n: Int): List<ByteArray> {
        if (n <= 0) return emptyList()
        val merged = ByteArray(buf.size + n)
        buf.copyInto(merged, 0)
        src.copyInto(merged, buf.size, 0, n)
        buf = merged
        if (buf.size < frameBytes) return emptyList()

        val out = ArrayList<ByteArray>(buf.size / frameBytes)
        var off = 0
        while (buf.size - off >= frameBytes) {
            out.add(buf.copyOfRange(off, off + frameBytes))
            off += frameBytes
        }
        buf = buf.copyOfRange(off, buf.size)
        return out
    }

    /** 停止采集：把不足一帧的残尾补零成最后一帧；没有残尾返回 null。 */
    fun drain(): ByteArray? {
        if (buf.isEmpty()) return null
        val last = ByteArray(frameBytes)
        buf.copyInto(last, 0, 0, buf.size)
        buf = ByteArray(0)
        return last
    }
}
