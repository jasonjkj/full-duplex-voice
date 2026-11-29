package com.zhiqiu.voice.shared.diagnostics

/**
 * 对话页「思考中」状态条文案。纯逻辑，JVM 可测。
 *
 * 快回复几乎停在 0 秒；慢（尤其 Gateway）时能看见是谁在想、想了多久。
 * 不造假进度：秒数只是本地进入 thinking 之后的墙钟。
 */
object ThinkingStatus {

    fun elapsedSec(startedAtMs: Long, nowMs: Long): Long {
        if (startedAtMs <= 0L || nowMs < startedAtMs) return 0L
        return (nowMs - startedAtMs) / 1000L
    }

    /** brain 空 = 还不知道档位，只报秒数。 */
    fun line(brainLabel: String, elapsedSec: Long): String {
        val sec = elapsedSec.coerceAtLeast(0)
        return if (brainLabel.isBlank()) "思考中 · ${sec}秒"
        else "思考中 · $brainLabel · ${sec}秒"
    }
}
