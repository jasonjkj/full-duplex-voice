package com.zhiqiu.voice.common.backoff

/**
 * 重连节奏：**指数退避 + 连续次数上限**（2026-11-19 改回上限）。
 *
 * 退避：1s,2s,4s,8s,16s,30s,30s…（步长封顶 30s）。连续 10 次（约 3 分钟）仍连不上 → 自动链熄灭：
 * 局域网用户出门断网后，30s 一次的后台重连会一直空转耗电，到顶就停。
 *
 * 熄灭**不等于永久放弃**（2026-11-08 D12 的自愈诉求仍然成立）：网络恢复、回前台、
 * 用户点「重连」都由 `VoiceEngine` 调 [reset] 重新开始，不必知道「一共试了几次」。
 *
 * 真正不该重试的情况**不是次数问题**，而是「无条件」：
 * 用户手动断开、鉴权失败(4401)、服务端 fatal —— 这些由 `VoiceEngine` 直接置 `userClosed`。
 *
 * 计数只在**收到 ready** 时归零：WS open ≠ 连上。手动重连会重置节奏。
 *
 * 纯 Kotlin，无 Android 依赖，JVM 可直接测。
 */
class ReconnectPolicy(
    private val baseMs: Long = 1_000L,
    private val capMs: Long = 30_000L,
    val maxAttempts: Int = MAX_ATTEMPTS,
) {

    /** 本次断线后已经排过的重连次数（收到 ready 时归零）。 */
    var attempts: Int = 0
        private set

    /** 连续自动重连次数已用尽：不再排下一次，等外部触发 [reset] 重新开始。 */
    val exhausted: Boolean get() = attempts >= maxAttempts

    /**
     * 下一次重连的等待毫秒数：1s,2s,4s,8s,16s,30s,30s…
     * 已到 [maxAttempts] 上限返回 `null`（自动重连链熄灭）。
     */
    fun nextDelayMs(): Long? {
        if (exhausted) return null
        attempts++
        val shift = minOf(attempts - 1, 16)      // 防 1 shl 溢出
        val exp = baseMs shl shift
        return minOf(exp, capMs)
    }

    /** 握手真成功（收到 ready）/ 手动重连 / 网络恢复后重新开始：次数与节奏一起归零。 */
    fun reset() {
        attempts = 0
    }

    companion object {
        /** 连续自动重连上限（与网页端 `ReconnectChain` 一致，约 3 分钟）。 */
        const val MAX_ATTEMPTS = 10
    }
}
