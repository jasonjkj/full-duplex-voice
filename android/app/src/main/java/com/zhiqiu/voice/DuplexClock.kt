package com.zhiqiu.voice

import com.zhiqiu.voice.protocol.Wire

/**
 * 全双工四条纪律的纯判定。`VoiceEngine` 只执行这里的决定，不在这里碰设备。
 *
 * 无 Android 依赖，JVM 单测直接跑。
 *  1. 握手前除 hello 外任何帧都不许发。
 *  2. 落后的 gen 直接丢；interrupt / done 只抬高世代，重连清零。
 *  3. 流式分片没收完不算排空；新音频取消上一句的播完待报。
 *  4. 能量打断要连续够帧；关键词模式客户端自己不打断。
 */
class DuplexClock(
    private val bargeNeedFrames: Int = Wire.BARGE_NEED_FRAMES,
) {
    enum class Outbound {
        HELLO, PING, PLAYBACK_DONE, BARGE_IN, MIC, TEXT, FLUSH, RESET
    }

    data class Audio(
        val accept: Boolean,
        val cancelPendingDone: Boolean,
        val stillReceiving: Boolean,
        val wholeSentence: Boolean,
    )

    data class Barge(val fire: Boolean)

    @Volatile var currentGen: Int = 0
        private set

    @Volatile var bargeMode: String = "keyword"
        private set

    /** 服务端是否发 turn_final 定界帧（ready.client.turn_final 能力位）。
     * 有 → 启用严格门控：必须先收到本轮 turn_final 才允许回报 playback_done；
     * 老服务端没有 → 保持旧去抖行为。 */
    @Volatile private var turnFinalCapable = false
    /** 已收到 turn_final 的世代；-1 = 本轮还没到定界。 */
    @Volatile private var finalGen = -1

    @Volatile private var handshakeSent = false
    @Volatile private var bargeRms = Wire.BARGE_RMS_FALLBACK
    @Volatile private var receiving = false
    /** 事件之一：播放器队列已排空（新音频到达即置回 false）。 */
    @Volatile private var queueDrained = false

    private var bargeStreak = 0
    private var lastFrameGen = -1
    private var lastFrameSentence = -1
    private var sentenceChunks = 0

    /** 新连接 = 服务端新建 Session，gen 从 0 起。不复位会把新会话音频整段丢掉。 */
    fun onConnect() {
        handshakeSent = false
        currentGen = 0
        lastFrameGen = -1
        lastFrameSentence = -1
        sentenceChunks = 0
        receiving = false
        finalGen = -1
        turnFinalCapable = false
        queueDrained = false
    }

    fun onHelloSent(ok: Boolean) {
        handshakeSent = ok
    }

    fun onLinkDown() {
        handshakeSent = false
    }

    /** 握手前只放行 hello。hello 发送失败也保持封口。 */
    fun allow(kind: Outbound): Boolean = kind == Outbound.HELLO || handshakeSent

    /** ready 没带的字段沿用上一轮，不发明默认策略。 */
    fun onReady(bargeMode: String?, bargeInRms: Float?, turnFinal: Boolean?) {
        bargeMode?.let { this.bargeMode = it }
        bargeInRms?.let { this.bargeRms = it }
        turnFinal?.let { this.turnFinalCapable = it }
    }

    /** 权威出声期定界（P1 根治）：服务端整轮音频下发完毕才发。只有收到本轮
     * turn_final 且队列排空，才允许回报 playback_done —— 否则 lookahead 句间
     * 空档会被当成「播完」，提前打断还在合成剩余句的在途 turn，丢句。
     *
     * 事件合流（2026-11-08）：这是两个事件之一；返回 true = 两个条件此刻都齐，
     * 调用方据此排一次上报。改前只在排空去抖里检查一次，turn_final 晚到就永不补报。 */
    fun onTurnFinal(gen: Int): Boolean {
        if (gen > currentGen) currentGen = gen
        if (gen >= currentGen) finalGen = gen
        return readyToReport()
    }

    /** 事件之二：播放器队列排空。返回 true = 两个条件此刻都齐（同上）。 */
    fun onQueueDrained(): Boolean {
        queueDrained = true
        return readyToReport()
    }

    /** 上报成功后调用：清掉排空标记与旧定界，等下一条音频 / 下一个 turn_final 重新置位。 */
    fun markPlaybackDoneSent() {
        queueDrained = false
        finalGen = -1        // 同一 gen 会连续跑多轮，旧 finalGen 留着会让下一轮提前放行
    }

    /** 两个事件此刻是否都齐（上报前再问一次，防「排空后新音频又进来」的竞态）。 */
    fun readyToReport(): Boolean =
        queueDrained && !receiving && handshakeSent &&
            (!turnFinalCapable || finalGen == currentGen)

    fun onMicLevel(rms: Float): Barge {
        if (bargeMode == "energy" && rms >= bargeRms) {
            bargeStreak++
            if (bargeStreak >= bargeNeedFrames) {
                bargeStreak = 0
                return Barge(fire = true)
            }
        } else {
            bargeStreak = 0
        }
        return Barge(fire = false)
    }

    fun onInterrupt(gen: Int) {
        currentGen = maxOf(currentGen, gen)
        finalGen = -1                     // 世代已换，旧定界帧作废
        queueDrained = false              // 打断已清空队列，等下一轮重新定界
    }

    fun onDone(gen: Int?) {
        gen?.let { currentGen = maxOf(currentGen, it) }
    }

    /**
     * 收下或丢弃一帧下行音频。
     * 旧世代：不收、也不取消已经排上的播完待报。
     * 新帧：取消句间待报；`last=false` 期间视为还在接收。
     */
    fun onAudio(gen: Int, sentence: Int, last: Boolean): Audio {
        if (gen < currentGen) {
            return Audio(
                accept = false,
                cancelPendingDone = false,
                stillReceiving = receiving,
                wholeSentence = false,
            )
        }
        if (gen != lastFrameGen || sentence != lastFrameSentence) {
            lastFrameGen = gen
            lastFrameSentence = sentence
            sentenceChunks = 0
        }
        sentenceChunks++
        val whole = sentenceChunks == 1 && last
        if (last) lastFrameSentence = -1
        receiving = !last
        queueDrained = false          // 新音频到达：队列不再处于「已排空」状态
        return Audio(
            accept = true,
            cancelPendingDone = true,
            stillReceiving = receiving,
            wholeSentence = whole,
        )
    }

    fun queueDrainedDelayMs(): Long = Wire.PLAYBACK_DONE_DEBOUNCE_MS

    /** 分片还在路上、握手断了、或用户已手动断开，都不回报播完。
     * 服务端支持 turn_final 时，还必须已收到本轮 turn_final（P1 根治，防丢句）。 */
    fun allowPlaybackDone(userClosed: Boolean): Boolean {
        if (userClosed || !handshakeSent || receiving) return false
        return if (turnFinalCapable) finalGen == currentGen else true
    }
}
