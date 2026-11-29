package com.zhiqiu.voice.shared.diagnostics

/**
 * 一轮对话的耗时分解。**纯 Kotlin，无 Android 依赖**（JVM 可测）。
 *
 * 为什么要有它：语音对话「慢」是一种体感，体感不能当 bug 提。
 * 把一轮拆成 判停 → 识别 → 思考 → 首声 四段，慢在哪一眼可见 ——
 * 也避免每次都去服务端日志里比对时间戳。
 *
 * 关于「判停」为什么是估计值：VAD 判停发生在服务端，客户端拿不到那个时刻。
 * 这里用**本地尾静音**近似（连续若干帧低于阈值），只用于显示，不参与任何链路决策。
 */
class TurnMeter {

    /** 本地判停：连续静音多少毫秒算「说完了」（与服务端 vad.silence_ms 同量级）。 */
    var silenceMs: Long = 450
    var silenceRms: Float = 0.012f

    private var loudAt = 0L          // 最后一次听到人声的时刻
    private var tEnd = 0L            // 估计的说完时刻
    private var tAsr = 0L            // 收到 transcript
    private var tLlm = 0L            // 收到第一个 delta
    private var tAudio = 0L          // 播放链路第一次出声
    private var armDone = false      // 本轮是否已记过「判停」

    private var ready = false

    /** 每个 mic 帧喂一次（主线程，已按 100ms 节流也可）。 */
    fun onLevel(rms: Float, now: Long = System.currentTimeMillis()) {
        if (rms >= silenceRms) {
            loudAt = now
            return
        }
        if (loudAt == 0L) return
        if (now - loudAt >= silenceMs && !armDone) {
            armDone = true
            tEnd = loudAt
            ready = true
        }
    }

    fun onTranscript(now: Long = System.currentTimeMillis()) {
        if (!ready) return           // 没追到人声（比如别人在放歌）→ 这轮不记
        tAsr = now
    }

    fun onFirstDelta(now: Long = System.currentTimeMillis()) {
        if (!ready) return
        if (tLlm == 0L) tLlm = now
    }

    fun onFirstAudio(now: Long = System.currentTimeMillis()) {
        if (!ready) return
        if (tAudio == 0L) tAudio = now
    }

    /** 一轮结束（AI 说完 / 被打断）：返回这一轮的分解；数据不全就返回 null。 */
    fun finish(): Report? {
        val r = take() ?: return null
        reset()
        return r
    }

    /** 中途快照（还在说话时也能看），不改状态。 */
    fun snapshot(): Report? = take()

    private fun take(): Report? {
        if (!ready || tEnd == 0L) return null
        val asrMs = if (tAsr > 0) tAsr - tEnd else null
        return Report(
            asrMs = asrMs,
            llmMs = if (tAsr > 0 && tLlm > 0) tLlm - tAsr else null,
            ttsMs = if (tLlm > 0 && tAudio > 0) tAudio - tLlm else null,
            totalMs = if (tAudio > 0) tAudio - tEnd else null
        )
    }

    fun reset() {
        loudAt = 0L; tEnd = 0L; tAsr = 0L; tLlm = 0L; tAudio = 0L
        armDone = false; ready = false
    }

    data class Report(
        val asrMs: Long?,
        val llmMs: Long?,
        val ttsMs: Long?,
        val totalMs: Long?
    ) {
        /** `识别 0.9s · 思考 6.2s · 首声 0.5s · 共 7.6s`；缺哪段就不显示哪段，不猜。 */
        fun text(): String {
            val p = mutableListOf<String>()
            asrMs?.let { p.add("识别 ${fmt(it)}") }
            llmMs?.let { p.add("思考 ${fmt(it)}") }
            ttsMs?.let { p.add("合成 ${fmt(it)}") }
            totalMs?.let { p.add("共 ${fmt(it)}") }
            return if (p.isEmpty()) "" else p.joinToString(" · ")
        }

        private fun fmt(ms: Long): String =
            if (ms >= 10_000) "${ms / 1000}s" else "${"%.1f".format(ms / 1000.0)}s"
    }
}
