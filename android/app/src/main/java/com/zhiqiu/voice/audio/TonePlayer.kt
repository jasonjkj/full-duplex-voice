package com.zhiqiu.voice.audio

import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTrack
import com.zhiqiu.voice.shared.diagnostics.VoiceLog
import kotlin.concurrent.thread
import kotlin.math.exp
import kotlin.math.max
import kotlin.math.sin

/**
 * 提示音：思考期「活着的轻声滴答」+ 接通/挂断一次性反馈。全部代码合成，不带音频文件。
 *
 * 2026-11-03 重做（主人反馈「还是难听、像做了延迟」）：
 *  - 旧版思考音是 260ms 长音 + 二次谐波 + 音高下滑，听感像电话忙音，尾巴又被当成「回声/延迟」；
 *  - 现版与网页定稿同口径（`web/src/voice.ts`）：**纯正弦、12ms 软起音、指数衰减、
 *    每声仅 90ms**，两短响一串、周期 1.1s。短 = 没有拖尾，不会听着「慢半拍」。
 *  - 新增接通（上行 C5→G5）/ 挂断（镜像下行 G5→C5）提示音，避开 880Hz 拨号音区，
 *    与网页完全一致；通话语义见 docs/2026-11-02-挂断与暂停-通话语义.md。
 *
 * 线程模型（沿用 2026-11-02 的修法）：
 *  - **常驻单线程**，`start()/stop()/playCue()` 只翻标志 + `notify`，零阻塞立即返回；
 *  - 音轨只被这一个线程读写，物理上不存在「两个写线程叠音」；
 *  - 一次性提示音（[Cue]）优先于思考滴答；放完立刻回到挂起，不参与滴答节奏。
 *
 * 三条纪律（沿用）：
 *  1. 代码合成，不带音频资源文件（音高/音量随手可调）。
 *  2. 走媒体音量通道（USAGE_MEDIA）：提示音通道会被很多 ROM 压到听不见。
 *  3. 绝不冒充「AI 出声」：状态判断只在 [com.zhiqiu.voice.VoiceService] 里做。
 */
class TonePlayer {

    /** 一次性通话反馈音。接通=上行，挂断=下行（与网页同设计）。 */
    enum class Cue { CONNECT, HANGUP }

    companion object {
        private const val RATE = 24000
        /** 思考滴答周期：网页定稿 1.1s（旧版 1.6s 太慢，像卡住）。 */
        private const val THINK_GAP_MS = 1100L
        /** 单声 90ms，两声响间隔 140ms —— 短促才不像忙音。 */
        private const val TICK_MS = 90
        private const val TICK_INNER_MS = 140
        /** 思考音刻意极轻：是提示，不是打扰。 */
        private const val TICK_AMP = 0.045f
        private const val TICK_HZ = 880.0

        /** 通话反馈音：220ms 一声、间隔 160ms。 */
        private const val CUE_NOTE_MS = 220
        private const val CUE_GAP_MS = 160
        private const val CUE_AMP = 0.06f
        private const val CUE_LO = 523.25   // C5
        private const val CUE_HI = 783.99   // G5
    }

    // 必须是 java.lang.Object：Kotlin 的 Any 不暴露 wait/notify
    private val lock = Object()

    @Volatile
    private var running = false

    @Volatile
    private var released = false

    /** 待播的一次性提示音（`null` = 没有）。由写线程取走，优先级高于滴答。 */
    private var pendingCue: ByteArray? = null

    private var thread: Thread? = null
    private var track: AudioTrack? = null

    private val tick: ByteArray by lazy(LazyThreadSafetyMode.NONE) { buildTick() }
    private val connectCue: ByteArray by lazy(LazyThreadSafetyMode.NONE) {
        buildCue(CUE_LO, CUE_HI, CUE_AMP)
    }
    private val hangupCue: ByteArray by lazy(LazyThreadSafetyMode.NONE) {
        buildCue(CUE_HI, CUE_LO, CUE_AMP * 0.85f)
    }

    /** 开始循环提示。已在响 = 幂等；只翻标志 + 唤醒，零阻塞。 */
    fun start() {
        synchronized(lock) {
            if (released) return
            running = true
            if (thread == null) {
                thread = thread(name = "zq-tone") { loop() }
            }
            lock.notifyAll()
        }
    }

    /**
     * 停止提示。**不 join、不碰音轨**（音轨是写线程自己的事），立即返回 ——
     * `join(300)` 在免费档状态切换快时会反复卡主线程。
     */
    fun stop() {
        synchronized(lock) {
            running = false
            lock.notifyAll()
        }
    }

    /** 播放一次性通话提示音（接通/挂断）。失败或被 release 后静默忽略。 */
    fun playCue(kind: Cue) {
        val data = when (kind) {
            Cue.CONNECT -> connectCue
            Cue.HANGUP -> hangupCue
        }
        synchronized(lock) {
            if (released) return
            pendingCue = data
            if (thread == null) {
                thread = thread(name = "zq-tone") { loop() }
            }
            lock.notifyAll()
        }
    }

    fun release() {
        synchronized(lock) {
            released = true
            running = false
            pendingCue = null
            lock.notifyAll()
        }
        val th = thread
        if (th != null) {
            th.join(800)
            thread = null
        }
        try {
            track?.stop()
            track?.release()
        } catch (e: Exception) {
            VoiceLog.log("提示音释放失败：${e.message}")
        }
        track = null
    }

    // ------------------------------------------------------------ 写线程（唯一碰音轨的线程）
    private fun loop() {
        val t = ensureTrack() ?: run {
            VoiceLog.log("提示音无法播放：音频轨创建失败", true)
            synchronized(lock) { if (!released) thread = null }   // 让下次 start 能重试
            return
        }
        try {
            t.play()
        } catch (e: Exception) {
            VoiceLog.log("提示音播放失败：${e.message}", true)
        }
        while (true) {
            val cue: ByteArray?
            synchronized(lock) {
                // 闲时挂起：思考没开始、也没有一次性提示音排队
                while (!running && pendingCue == null && !released) {
                    try {
                        lock.wait()
                    } catch (_: InterruptedException) {
                        return
                    }
                }
                if (released) return
                cue = pendingCue
                pendingCue = null
            }
            if (cue != null) {
                write(t, cue)     // 一次性提示音：放完立刻回到挂起/滴答判断
                continue
            }
            write(t, tick)
            var stopped = false
            synchronized(lock) {
                if (released) return
                if (!running) {
                    // 写完才发现被停了：掐掉缓冲里还没播完的尾巴，回顶部挂起
                    hush(t)
                    stopped = true
                } else {
                    try {
                        lock.wait(THINK_GAP_MS)   // 间隔可被 stop/playCue/release 立刻唤醒
                    } catch (_: InterruptedException) {
                        return
                    }
                    if (released) return
                    if (!running) hush(t)         // stop 在间隔期到来：别留尾巴
                }
            }
            if (stopped) continue
        }
    }

    private fun write(t: AudioTrack, data: ByteArray) {
        try {
            var off = 0
            while (off < data.size) {
                val n = t.write(data, off, data.size - off)
                if (n <= 0) break
                off += n
            }
        } catch (e: Exception) {
            VoiceLog.log("提示音播放失败：${e.message}", true)
            hush(t)   // 写失败别死循环刷日志，静默等下一轮
        }
    }

    /** 暂停并清空缓冲（下次写会重新起播），随后保持 play 态等数据。 */
    private fun hush(t: AudioTrack) {
        try {
            t.pause()
            t.flush()
            t.play()
        } catch (e: Exception) {
            VoiceLog.log("提示音停止失败：${e.message}")
        }
    }

    private fun ensureTrack(): AudioTrack? {
        track?.let { return it }
        val mask = AudioFormat.CHANNEL_OUT_MONO
        val min = AudioTrack.getMinBufferSize(RATE, mask, AudioFormat.ENCODING_PCM_16BIT)
        if (min <= 0) return null
        return try {
            AudioTrack.Builder()
                .setAudioAttributes(
                    AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_MEDIA)
                        .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC)
                        .build()
                )
                .setAudioFormat(
                    AudioFormat.Builder()
                        .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                        .setSampleRate(RATE)
                        .setChannelMask(mask)
                        .build()
                )
                // 只留 200ms：提示音本来就短，缓冲越大，flush/起播越容易「慢半拍」
                .setBufferSizeInBytes(max(min, RATE / 1000 * 2 * 200))
                .setTransferMode(AudioTrack.MODE_STREAM)
                .build()
                .also { track = it }
        } catch (_: Exception) {
            null
        }
    }

    /** 思考滴答：两声短促「嗒·嗒」，周期由写线程控制。 */
    private fun buildTick(): ByteArray {
        val out = ByteArray(RATE / 1000 * (TICK_MS * 2 + TICK_INNER_MS) * 2)
        writeNote(out, 0, TICK_HZ, TICK_MS, TICK_AMP)
        writeNote(out, RATE / 1000 * (TICK_MS + TICK_INNER_MS), TICK_HZ, TICK_MS, TICK_AMP)
        return out
    }

    /** 一次性提示音：两个音的 Cue（上行=接通 / 下行=挂断）。 */
    private fun buildCue(f1: Double, f2: Double, amp: Float): ByteArray {
        val out = ByteArray(RATE / 1000 * (CUE_NOTE_MS * 2 + CUE_GAP_MS) * 2)
        writeNote(out, 0, f1, CUE_NOTE_MS, amp)
        writeNote(out, RATE / 1000 * (CUE_NOTE_MS + CUE_GAP_MS), f2, CUE_NOTE_MS, amp)
        return out
    }

    /**
     * 一个极简软音：纯正弦 + 12ms 线性软起音 + 指数衰减，边界归零。
     * 不加谐波、不做音高滑动 —— 那两样正是旧版「像蜂鸣/有拖尾」的来源。
     */
    private fun writeNote(out: ByteArray, startSample: Int, freq: Double, ms: Int, amp: Float) {
        val n = RATE / 1000 * ms
        val attack = RATE / 1000 * 12
        val tau = ms / 1000.0 * 0.45
        for (i in 0 until n) {
            val idx = startSample + i
            if (idx * 2 + 1 >= out.size) return
            val t = i.toDouble() / RATE
            var env = exp(-t / tau)
            if (i < attack) env *= i.toDouble() / attack
            val v = sin(2 * Math.PI * freq * t) * env
            val s = (v * amp * Short.MAX_VALUE).toInt()
                .coerceIn(Short.MIN_VALUE.toInt(), Short.MAX_VALUE.toInt())
            out[idx * 2] = (s and 0xff).toByte()
            out[idx * 2 + 1] = ((s shr 8) and 0xff).toByte()
        }
    }
}
