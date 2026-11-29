package com.zhiqiu.voice.feature.sessions

import com.zhiqiu.voice.data.Conversation
import com.zhiqiu.voice.data.Msg
import com.zhiqiu.voice.data.TYPE_IMAGE
import com.zhiqiu.voice.data.TYPE_TEXT
import com.zhiqiu.voice.data.TYPE_VIDEO

/** 预览最多这么多字（够看清一句，又不把列表撑成两行）。 */
const val PREVIEW_MAX_CHARS = 40

/** 相邻消息间隔超过这个值 = 用户离开了，这段空白不算「有效对话时长」。 */
const val TALK_GAP_CAP_MS = 60_000L

/** 压平空白 + 截断。纯函数，无 Android 依赖。 */
fun previewText(text: String, max: Int = PREVIEW_MAX_CHARS): String {
    val flat = text.replace(Regex("\\s+"), " ").trim()
    return if (flat.length <= max) flat else flat.take(max - 1).trimEnd() + "…"
}

/** 有效对话时长：只累加 ≤ [TALK_GAP_CAP_MS] 的相邻间隔。 */
fun talkDurationMs(messages: List<Msg>, gapCapMs: Long = TALK_GAP_CAP_MS): Long {
    if (messages.size < 2) return 0L
    var total = 0L
    for (i in 1 until messages.size) {
        val gap = messages[i].ts - messages[i - 1].ts
        if (gap in 0..gapCapMs) total += gap
    }
    return total
}

fun durationText(spanMs: Long): String {
    if (spanMs < 60_000L) return "<1 分钟"
    val minutes = spanMs / 60_000L
    if (minutes < 60) return "$minutes 分钟"
    val h = minutes / 60
    val m = minutes % 60
    return if (m == 0L) "$h 小时" else "$h 小时 $m 分"
}

/** 列表项一行摘要：`最后一句（截断）· 有效时长`；不足 1 分钟不显示时长（避免噪音）。 */
fun sessionSummary(c: Conversation): String {
    val last = c.messages.lastOrNull() ?: return ""
    val body = when (last.type) {
        TYPE_TEXT -> previewText(last.content)
        TYPE_IMAGE -> "[图片]"
        TYPE_VIDEO -> "[视频]"
        else -> "[语音]"
    }
    val span = talkDurationMs(c.messages)
    return if (span < 60_000L) body else "$body · ${durationText(span)}"
}
