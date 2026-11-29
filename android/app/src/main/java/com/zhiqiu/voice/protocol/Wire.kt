package com.zhiqiu.voice.protocol

import org.json.JSONObject
import kotlin.math.sqrt

/**
 * WS 协议 v1 的**纯逻辑层**（无任何 Android 依赖，JVM 单测可直接跑）。
 *
 * 契约来源：`docs/2026-10-31-全双工语音服务-架构设计.md §五`，与浏览器真源 `web/src/voice.ts` 逐字段对齐。
 *
 * 关键约定：
 *  - 上行：裸 PCM16LE / 16kHz / 单声道二进制帧，20ms 一帧（320 采样 = 640B），无包头。
 *  - 下行：二进制帧 = `[0:4) u32 大端 header_len` + JSON 头 + payload。
 *  - JSON 头 `last` 是可选分片位：true=本句最后一片，false=还有后续，缺省视作整句。
 *  - mime 可能是 `audio/pcm;rate=24000;bits=16;ch=1`（B 档主线，零伪影）或 `audio/mpeg`（A 档兜底）。
 */
object Wire {
    const val TARGET_RATE = 16000
    const val FRAME_SAMPLES = 320
    const val FRAME_BYTES = FRAME_SAMPLES * 2

    const val BARGE_NEED_FRAMES = 3
    const val BARGE_RMS_FALLBACK = 0.02f

    const val PING_INTERVAL_MS = 20_000L
    const val WS_CLOSE_UNAUTHORIZED = 4401
    /** 排空去抖：只在「排空 / turn_final」两个事件之间合并抖动，不再是唯一判定手段。 */
    const val PLAYBACK_DONE_DEBOUNCE_MS = 100L

    /**
     * 解析下行二进制帧。`type=audio` 是语音；`image` / `video` 是微信同款附件
     * （服务端从 ``MEDIA:`` 标签拆出来的图片或视频，可按 part 分片）。
     * 任何不合法处返回 null，一帧坏帧不能掀掉整条连接。
     */
    fun parseFrame(bytes: ByteArray, len: Int = bytes.size): DownlinkFrame? {
        if (len < 4) return null
        val headerLen = ((bytes[0].toInt() and 0xff) shl 24) or
            ((bytes[1].toInt() and 0xff) shl 16) or
            ((bytes[2].toInt() and 0xff) shl 8) or
            (bytes[3].toInt() and 0xff)
        if (headerLen <= 0 || len < 4 + headerLen) return null
        val header = try {
            JSONObject(String(bytes, 4, headerLen, Charsets.UTF_8))
        } catch (e: Exception) {
            return null
        }
        val type = header.optString("type", "")
        if (type != "audio" && type != "image" && type != "video") return null
        return DownlinkFrame(
            type = type,
            gen = header.optInt("gen", 0),
            seq = header.optInt("seq", 0),
            sentence = header.optInt("sentence", 0),
            mime = header.optString("mime", if (type == "audio") "audio/mpeg" else ""),
            last = if (header.has("last")) header.optBoolean("last", true) else true,
            part = header.optInt("part", 0),
            name = header.optString("name", ""),
            payload = bytes.copyOfRange(4 + headerLen, len)
        )
    }

    fun parseAudioFrame(bytes: ByteArray, len: Int = bytes.size): AudioFrame? {
        val frame = parseFrame(bytes, len) ?: return null
        if (frame.type != "audio") return null
        return AudioFrame(
            gen = frame.gen,
            seq = frame.seq,
            sentence = frame.sentence,
            mime = frame.mime,
            last = frame.last,
            payload = frame.payload
        )
    }

    /**
     * 解析 `audio/pcm;rate=24000;bits=16;ch=1`；非 pcm 返回 null（走 mp3 解码路径）。
     */
    fun parsePcmMime(mime: String): PcmFormat? {
        if (!mime.startsWith("audio/pcm")) return null
        return PcmFormat(
            rate = numParam(mime, "rate", 24000),
            bits = numParam(mime, "bits", 16),
            channels = numParam(mime, "ch", 1)
        )
    }

    private fun numParam(mime: String, key: String, dflt: Int): Int {
        val hit = Regex("(?:^|[;\\s])$key=(\\d+)").find(mime) ?: return dflt
        return hit.groupValues[1].toIntOrNull() ?: dflt
    }

    /** s16le 小端 → 归一化 RMS（0..1）。本地打断判定与 UI 电平条共用同一算法。 */
    fun rmsOf(bytes: ByteArray, len: Int = bytes.size): Float {
        val n = len / 2
        if (n <= 0) return 0f
        var sum = 0.0
        var i = 0
        while (i + 1 < len) {
            val s = (((bytes[i].toInt() and 0xff) or (bytes[i + 1].toInt() shl 8)).toShort()).toFloat() / 32768f
            sum += s * s
            i += 2
        }
        return sqrt(sum / n).toFloat()
    }
}

/** 下行二进制帧：音频，或一张图片 / 一段视频（可分片）。 */
data class DownlinkFrame(
    val type: String,
    val gen: Int,
    val seq: Int,
    val sentence: Int,
    val mime: String,
    val last: Boolean,
    val part: Int,
    val name: String,
    val payload: ByteArray
)

/** 拼齐的一张图片或一段视频。 */
data class InboundMedia(
    val kind: String,
    val mime: String,
    val name: String,
    val bytes: ByteArray
)

/**
 * 把同一 seq 的 image/video 分片按 part 拼回去。缺片就继续等；last 标出最后一片。
 *
 * 半截桶有两个出口（与 `web/src/protocol.ts` 的 `MediaAssembler` 同口径）：
 *  - [abort]：服务端发 `media_abort`（打断取消 / 分片中途失败）→ 丢掉 `gen:seq` 这一组
 *    已收分片；之后迟到的分片也不会拼出半张图、更不会交给上层渲染。
 *  - TTL：超过 [ttlMs] 仍没收到 `last` 的桶由 [sweep] 回收，避免真机上半途断链后
 *    残片一直占内存。默认 [DEFAULT_TTL_MS] = 8s，依据：同一组媒体分片是同一轮 turn
 *    连续下发的，局域网正常一秒级收完；8s 留一个数量级余量，又不至于把残桶留太久
 *    （与 Web 端 `new MediaAssembler()` 的缺省 TTL 逐字一致）。
 *
 * `now` 注入时钟，JVM 单测不必 sleep。
 */
class MediaAssembler(
    private val ttlMs: Long = DEFAULT_TTL_MS,
    private val now: () -> Long = System::currentTimeMillis
) {
    companion object {
        /** 半截媒体桶的存活上限（毫秒）。依据见类注释。 */
        const val DEFAULT_TTL_MS = 8_000L
    }

    private class Acc(
        val kind: String,
        val mime: String,
        val name: String,
        val createdAt: Long,
        val parts: MutableMap<Int, ByteArray> = mutableMapOf(),
        var lastIndex: Int? = null
    )

    private val open = HashMap<String, Acc>()

    /** 丢弃所有在途分片（重连 / 挂断 / 打断）。 */
    fun clear() {
        open.clear()
    }

    /**
     * `media_abort`：丢掉 `gen:seq` 这一组（协议里没有「全部」语义，只按组作废）。
     * @return true = 确实有半截桶被丢掉；false = 本来就没收过或已拼完。
     */
    fun abort(gen: Int, seq: Int): Boolean = open.remove("$gen:$seq") != null

    /**
     * 超时回收：返回本次清掉的桶数。
     * `push` 时会顺带跑一次；调用方还需在心跳里周期性调它 —— 否则「只到达一半、
     * 之后再也不来分片」的桶永远等不到下一次 `push`，也就永远清不掉。
     */
    fun sweep(): Int {
        val t = now()
        var dropped = 0
        val it = open.entries.iterator()
        while (it.hasNext()) {
            if (t - it.next().value.createdAt >= ttlMs) {
                it.remove()
                dropped++
            }
        }
        return dropped
    }

    /** 当前在途桶数（单测与真机排查用）。 */
    val size: Int get() = open.size

    fun push(frame: DownlinkFrame): InboundMedia? {
        if (frame.type != "image" && frame.type != "video") return null
        sweep()
        val key = "${frame.gen}:${frame.seq}"
        val acc = open.getOrPut(key) {
            Acc(
                kind = frame.type,
                mime = frame.mime,
                name = frame.name.ifBlank { frame.type },
                createdAt = now()
            )
        }
        if (frame.part >= 0) acc.parts[frame.part] = frame.payload
        if (frame.last) acc.lastIndex = frame.part
        val last = acc.lastIndex ?: return null
        if (last < 0) return null
        for (i in 0..last) {
            if (!acc.parts.containsKey(i)) return null
        }
        var size = 0
        for (i in 0..last) size += acc.parts.getValue(i).size
        val out = ByteArray(size)
        var offset = 0
        for (i in 0..last) {
            val part = acc.parts.getValue(i)
            part.copyInto(out, offset)
            offset += part.size
        }
        open.remove(key)
        return InboundMedia(acc.kind, acc.mime, acc.name, out)
    }
}

/** 下行音频帧解包结果 */
data class AudioFrame(
    val gen: Int,
    val seq: Int,
    val sentence: Int,
    val mime: String,
    val last: Boolean,
    val payload: ByteArray
) {
    override fun equals(other: Any?): Boolean {
        if (this === other) return true
        if (other !is AudioFrame) return false
        return gen == other.gen && seq == other.seq && sentence == other.sentence &&
            mime == other.mime && last == other.last && payload.contentEquals(other.payload)
    }

    override fun hashCode(): Int {
        var r = gen
        r = 31 * r + seq
        r = 31 * r + sentence
        r = 31 * r + mime.hashCode()
        r = 31 * r + last.hashCode()
        return r
    }
}

data class PcmFormat(val rate: Int, val bits: Int, val channels: Int) {
    /** 只支持 s16le——服务端发出的就是这个，别的位深直接判不支持，不猜。 */
    fun isSupported(): Boolean = bits == 16 && channels in 1..2
}
