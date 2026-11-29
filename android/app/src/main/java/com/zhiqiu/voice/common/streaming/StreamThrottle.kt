package com.zhiqiu.voice.common.streaming

/**
 * 流式增量节流器（纯 Kotlin，无 Android 依赖，JVM 可测）。
 *
 * 为什么要有它：服务端按 SSE chunk 推 delta，一片一片地来；界面若**每片都重绘一次**
 * 整条气泡，长回答时就是「频率 × O(n) 成本」在烧主线程。这里把增量按固定帧率合并，
 * 让重绘次数与文本长度解耦。
 *
 * 契约（MainActivity 只依赖这三条，改之前先看 StreamThrottleTest）：
 *  1. **首片立即吐**：不为了节流给首字加延迟；之后每 [frameMs] 最多吐一帧，
 *     期间攒下的字合并成一帧一起吐。
 *  2. **一个字都不许丢**：吐出顺序与入参顺序一致；[flush] 必须能把尾巴全拿出来
 *     （turn 结束 / 正常收尾一律先 flush 再定稿）。
 *  3. **[clear] 是「丢弃」语义**：切会话 / 挂断时把尾巴扔掉，绝不吐到别的会话或多个字。
 */
class StreamThrottle(
    private val frameMs: Long = DEFAULT_FRAME_MS,
    private val clock: () -> Long = { System.currentTimeMillis() },
) {

    companion object {
        /** ≈25fps：肉眼已连贯，又比逐片重绘少一个数量级。 */
        const val DEFAULT_FRAME_MS = 40L
    }

    private val pending = StringBuilder()

    /** 上一次真正吐帧的时刻。初值取极小值 = 首片一定立即吐。 */
    private var lastAt = Long.MIN_VALUE / 2

    /** 有没有攒着没吐的字。 */
    fun hasPending(): Boolean = pending.isNotEmpty()

    /**
     * 收一段增量。非空 = 立刻画这段（已含之前攒下的）；null = 未到帧点，先攒着，
     * 调用方按 [delayMs] 安排一次定时 flush。
     */
    fun push(text: String): String? {
        if (text.isNotEmpty()) pending.append(text)
        return takeIfDue()
    }

    /** 距下一次可画的剩余毫秒（0 = 现在就能画；无待吐内容也返回 0）。 */
    fun delayMs(): Long {
        if (pending.isEmpty()) return 0L
        val wait = frameMs - (clock() - lastAt)
        return if (wait <= 0L) 0L else wait
    }

    /** 立刻把攒下的全拿出来（收尾用）；没有待吐内容返回 null。 */
    fun flush(): String? {
        if (!hasPending()) return null
        return drain()
    }

    /** 丢弃尾巴（切会话 / 挂断 / 断链）：不吐、不留。 */
    fun clear() {
        pending.setLength(0)
    }

    private fun takeIfDue(): String? {
        if (!hasPending()) return null
        if (clock() - lastAt < frameMs) return null
        return drain()
    }

    private fun drain(): String {
        lastAt = clock()
        val s = pending.toString()
        pending.setLength(0)
        return s
    }
}
