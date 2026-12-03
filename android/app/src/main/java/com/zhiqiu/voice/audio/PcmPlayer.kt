package com.zhiqiu.voice.audio

import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTrack
import android.media.MediaPlayer
import android.os.SystemClock
import kotlin.concurrent.thread
import kotlin.math.max
import kotlin.math.sqrt
import java.util.ArrayDeque
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * 下行播放：单声道/立体声 s16le PCM → `AudioTrack` MODE_STREAM，**阻塞写天然背靠背**，句间无缝。
 *
 * 队列元素两种（保序的关键：WM 到达序 = 句子序）：
 *  - `PcmItem`   直通（B 档主线，`audio/pcm`）——采样级首尾相接，零边界伪影；
 *  - `EncodedItem` 压缩格式。**整句一片**交 `MediaPlayer` 一次播完；**流式分片**才走
 *    `Mp3Decoder`（MediaCodec），两者都在同一个写线程里串行，天然保序。
 *
 * 停播（打断）：pause + flush + 清队列；`writtenFrames` 归零，旧的队列不再有机会插进来。
 * 排空回报：`headPosition >= writtenFrames` 且队列空且不在流式接收中 → 回调 `onQueueEmpty`，
 * 由上层去抖 300ms 后发 `playback_done`（防句间空档误报，见 spec §5.3）。
 */
class PcmPlayer(
    private val onQueueEmpty: () -> Unit,
    private val onError: (String) -> Unit,
    /** AudioTrack 缓冲时长（毫秒）。**这是端到端延迟的最大单点**，见 [ensureTrack]。 */
    var bufferMs: Int = DEFAULT_BUFFER_MS,
    /** 每一次「从静默转为开始出声」回调一次（上层用来停提示音 / 记「首声」耗时）。 */
    private val onPlayingStart: (() -> Unit)? = null,
    /**
     * 播放电平 0..1（节流 100ms）：给 UI 做「声波随音量」用，不参与任何音频处理。
     * 整句 mp3 走 `MediaPlayer` 时拿不到 PCM，这里不会有回调（上层用状态兜底）。
     */
    private val onPlayLevel: ((Float) -> Unit)? = null,
    /** 某一「句」真正开始出声时回调（参数是服务端音频帧里的 sentence 序号）。 */
    private val onSentenceStart: ((Int) -> Unit)? = null
) {

    companion object {
        /** 200ms：够扛 WS 抖动，又不至于让 AI 说话慢半拍。 */
        const val DEFAULT_BUFFER_MS = 200
        /** 省电流派（设置里可切）：缓冲翻倍，卡顿更少，代价是首声再晚 200ms。 */
        const val STEADY_BUFFER_MS = 400
    }
    sealed class Item
    data class PcmItem(val pcm: ByteArray, val rate: Int, val channels: Int,
                       val sentence: Int = -1) : Item()
    /**
     * `whole=true`：这一帧就是**整句** mp3（一句一片、`last=true`）。
     * 整句交 `MediaPlayer` 一次性播，不走 `MediaCodec` 手工喂分片路径
     * （2026-11-02 实测：那条路径在真机上直接抛「Pending dequeue output buffer request
     *  cancelled」，一句都放不出来；见 docs/pitfalls.md）。
     */
    data class EncodedItem(
        val data: ByteArray,
        val mime: String,
        val last: Boolean,
        val whole: Boolean = false,
        val sentence: Int = -1
    ) : Item()

    // 必须是 java.lang.Object：Kotlin 的 Any 不暴露 wait/notify
    private val lock = Object()
    private val queue = ArrayDeque<Item>()
    private var track: AudioTrack? = null
    private var trackRate = 0
    private var trackChannels = 0

    /** 被系统 duck（导航/通知压音量）时只降音量，不停播（D11）。 */
    @Volatile private var ducked = false

    @Volatile
    private var writtenFrames = 0L
    private var emptyReported = true
    private var writer: Thread? = null
    private var lastLevelAt = 0L

    @Volatile
    private var receiving = false   // 本句还有分片在路上（last=false 已收、last=true 未收）

    @Volatile
    private var running = false

    /** mp3 解码输出的参数（由解码器回调写入，写线程随即据此建/切 track） */
    private var pendingRate = 24_000
    private var pendingChannels = 1

    private val decoder: Mp3Decoder = Mp3Decoder(
        onPcm = { bytes -> writePcm(bytes, pendingRate, pendingChannels) },
        onFormat = { rate, ch -> pendingRate = rate; pendingChannels = ch },
        // 解码失败也必须汇报「排空」：否则服务端一直在等 playback_done，卡在出声期 30s，
        // 用户看到的现象就是「只能对话一轮，第二轮怎么说都没反应」。
        onError = { msg -> onError(msg); reportIfIdle() }
    )

    /** 正在用 `MediaPlayer` 播的整句（打断时由 [stopAll] 喊停）。 */
    @Volatile
    private var oneShot: MediaPlayer? = null

    /**
     * 蓝牙 Hands-Free 双工时切 [AudioAttributes.USAGE_VOICE_COMMUNICATION]，
     * 否则保持 [AudioAttributes.USAGE_MEDIA]（外放响度 / 媒体音量键）。
     * 切换后丢弃当前 AudioTrack，下一帧按新 USAGE 重建。
     */
    @Volatile
    private var communicationPlayback = false

    /** 通话路由裁决后调用：true = 通信 USAGE（MCP01 等），false = 媒体 USAGE。 */
    fun setCommunicationPlayback(on: Boolean) {
        if (communicationPlayback == on) return
        communicationPlayback = on
        synchronized(lock) {
            try {
                track?.pause()
            } catch (_: Exception) {
            }
            try {
                track?.flush()
            } catch (_: Exception) {
            }
            try {
                track?.release()
            } catch (_: Exception) {
            }
            track = null
            trackRate = 0
            trackChannels = 0
        }
    }

    private fun playbackUsage(): Int =
        if (communicationPlayback) AudioAttributes.USAGE_VOICE_COMMUNICATION
        else AudioAttributes.USAGE_MEDIA

    /**
     * 打断世代：每次 [stopAll] / [release] +1。整句播放开始时记下当时的值，
     * 循环里发现变了就立刻退出 —— 用世代号而不是布尔标记，是因为布尔标记
     * 「清一次就得想清楚谁来复位」，一旦漏复位，打断之后所有整句都会不出声。
     */
    @Volatile
    private var cutSeq = 0

    /** 上一次已经通知过的句号：同一句的多片只回调一次。 */
    private var lastNotifiedSentence = -1

    /**
     * 二期-4「先暂停后裁决」：暂停只冻住硬件与本轮后续写入，**不清队列、不 flush**；
     * resume 从断点续播。打断仍走 [stopAll]（丢弃语义）。
     */
    @Volatile
    private var paused = false
    // 「播放时钟」= 墙钟 − 累计暂停时长：整句 mp3 的超时判据用它，避免暂停期间被判超时截断。
    private var pausedSinceMs = 0L
    @Volatile
    private var pausedTotalMs = 0L

    private fun playClockNow(): Long = System.currentTimeMillis() - pausedTotalMs

    private fun markPaused() {
        if (paused) return
        paused = true
        pausedSinceMs = System.currentTimeMillis()
    }

    private fun markResumed() {
        if (pausedSinceMs > 0) {
            pausedTotalMs += System.currentTimeMillis() - pausedSinceMs
            pausedSinceMs = 0L
        }
        paused = false
    }

    /** 冻结播放：AudioTrack 停在断点；写线程阻塞在 write 上，天然不再消耗缓冲。 */
    fun pause() {
        markPaused()
        try {
            oneShot?.pause()
        } catch (_: Exception) {
        }
        try {
            track?.pause()
        } catch (_: Exception) {
        }
    }

    fun resume() {
        markResumed()
        try {
            oneShot?.start()
        } catch (_: Exception) {
        }
        synchronized(lock) { lock.notifyAll() }
        try {
            val t = track
            if (t != null && t.playState != AudioTrack.PLAYSTATE_PLAYING) t.play()
        } catch (_: Exception) {
        }
        // 暂停期 checkDrained 会早退（playState 非 PLAYING）；若缓冲恰在那期间播空，
        // 这次排空回调就永远错过 → 上层 `queueDrained` 不再置位、等不到 playback_done，
        // 只能靠服务端 cap 兜底（长音频 ≈ 3s + 音频时长）。恢复时补一次检查。
        checkDrained()
    }

    /**
     * 误打断续播：冻结播放并**保留**队列（与 [pause] 同义，名字表达「可能还要接着播」）。
     * 服务端 `interrupt.retain_ms > 0` 时用它，而不是 [stopAll]。
     */
    fun hold() = pause()

    /** 丢弃保留队列（续播窗口到期 / 新世代音频到达 / 挂断）：停播并清空缓冲。 */
    fun dropHeld() = stopAll()

    fun enqueue(item: Item) {
        synchronized(lock) {
            queue.addLast(item)
            emptyReported = false
            lock.notifyAll()
        }
        ensureWriter()
    }

    fun setReceiving(v: Boolean) {
        receiving = v
        if (!v) synchronized(lock) { lock.notifyAll() }
    }

    /** 音频水位（只给日志/排障用）：待播条数 + 已写入帧数 + 分片是否仍在路上。 */
    fun backlog(): String = synchronized(lock) {
        "queue=${queue.size} written=$writtenFrames receiving=$receiving"
    }

    /** 本地/服务端打断：立即停播并丢弃队列里所有旧数据。 */
    fun stopAll() {
        cutSeq++
        lastNotifiedSentence = -1
        markResumed()
        try {
            oneShot?.stop()
        } catch (_: Exception) {
        }
        // 唤醒可能正停在暂停等待里的写线程：它醒来看到 cutSeq 变了就收手，
        // 不会把打断后的残片再写进新世代（2026-11-13 A1/A2）。
        synchronized(lock) {
            queue.clear()
            lock.notifyAll()
        }
        try {
            track?.pause()
            track?.flush()
        } catch (_: Exception) {
        }
        writtenFrames = 0
        emptyReported = true
        receiving = false
        decoder.release()
        onPlayLevel?.invoke(0f)
    }

    fun release() {
        cutSeq++
        markResumed()
        try {
            oneShot?.stop()
        } catch (_: Exception) {
        }
        running = false
        synchronized(lock) { lock.notifyAll() }
        writer?.join(400)
        writer = null
        decoder.release()
        try {
            track?.stop()
            track?.release()
        } catch (_: Exception) {
        }
        track = null
    }

    private fun ensureWriter() {
        if (writer != null && running) return
        running = true
        writer = thread(name = "zq-play", priority = Thread.MAX_PRIORITY) { loop() }
    }

    private fun loop() {
        while (running) {
            var picked: Item? = null
            synchronized(lock) {
                if (queue.isEmpty()) lock.wait(100) else picked = queue.removeFirst()
            }
            if (picked == null) {
                checkDrained()
                continue
            }
            // 转成非捕获的 val 再分派：上面的 var 被 synchronized 块改过，直接 when 无法 smart cast
            val item = picked!!
            // 这一句真正开始出声（不是合成完/入队那一刻），逐句字幕据此高亮
            val sentence = when (item) {
                is PcmItem -> item.sentence
                is EncodedItem -> item.sentence
            }
            if (sentence >= 0 && sentence != lastNotifiedSentence) {
                lastNotifiedSentence = sentence
                onSentenceStart?.invoke(sentence)
            }
            try {
                when (item) {
                    is PcmItem -> writePcm(item.pcm, item.rate, item.channels)
                    is EncodedItem ->
                        if (item.whole) playWholeMp3(item) else decoder.feed(item.data, item.last)
                }
            } catch (e: Exception) {
                onError("播放失败：${e.message}")
            }
        }
    }

    /** 缓冲字节数 = 目标时长，但不低于设备最小值（低于最小值 AudioTrack 会拒绝）。 */
    private fun bufferBytesFor(rate: Int, channels: Int, minBuf: Int): Int =
        max(minBuf, rate / 1000 * channels * 2 * bufferMs)

    /**
     * 暂停中就在这里等，**不取片、不丢片**；返回 false = 已打断/释放，调用方立即收手。
     * 暂停期服务端仍在出音频，等待期间队列继续攒（2026-11-13 主人拍板：先存着，
     * 等裁决知道用户到底说没说话，再决定要不要丢）。
     */
    private fun awaitUnpaused(epoch: Int): Boolean {
        synchronized(lock) {
            while (paused && running && epoch == cutSeq) {
                lock.wait(50)
            }
        }
        return running && epoch == cutSeq
    }

    // ------------------------------------------------------------- 播放 / 队列
    /** 阻塞写完整段 PCM（返回时数据已全部进缓冲），累计帧数用于排空判定。 */
    private fun writePcm(bytes: ByteArray, rate: Int, channels: Int) {
        emitPlayLevel(bytes)
        val epoch = cutSeq
        if (!awaitUnpaused(epoch)) return
        val t = ensureTrack(rate, channels) ?: return
        if (!paused && t.playState != AudioTrack.PLAYSTATE_PLAYING) {
            t.play()
            onPlayingStart?.invoke()
        }
        var off = 0
        while (off < bytes.size) {
            val n = t.write(bytes, off, bytes.size - off)
            if (n <= 0) {
                // 打断 / 挂断 / 释放会在写线程还没退出时 pause+flush（甚至 release）同一个
                // track，此刻 write 会直接返回 0 —— 是主动停播的必然竞态，不是播放故障，
                // 别报红字（2026-11-03 真机日志：挂断后 1ms 冒出 `write 失败 code=0`）。
                if (epoch != cutSeq || !running) return
                if (paused) {
                    // 二期-4 暂停：**同一段原地重试**，不许丢（2026-11-13 A1 修）。
                    // 修前这里直接 return，暂停 1.5s 把攒着的几十片全丢光 → 恢复后无声/跳段。
                    awaitUnpaused(epoch)
                    continue
                }
                onError("AudioTrack.write 失败 code=$n")
                return
            }
            off += n
        }
        // 写到一半被停播：不记账，免得给已经 flush 掉的 track 留下幻影帧数
        if (epoch != cutSeq) return
        writtenFrames += bytes.size / 2 / channels
        emptyReported = false
    }

    /**
     * 从一段 s16le PCM 算 RMS 抛给 UI，**节流 100ms**。
     * 只在写线程跑、只做一次线性扫描，不引入缓冲或拷贝。
     */
    private fun emitPlayLevel(bytes: ByteArray) {
        val cb = onPlayLevel ?: return
        val now = SystemClock.elapsedRealtime()
        if (now - lastLevelAt < 100) return
        val n = bytes.size / 2
        if (n <= 0) return
        lastLevelAt = now
        var sum = 0.0
        var i = 0
        while (i + 1 < bytes.size) {
            val s = (bytes[i + 1].toInt() shl 8) or (bytes[i].toInt() and 0xFF)
            sum += s.toDouble() * s
            i += 2
        }
        cb((sqrt(sum / n) / 32768.0).toFloat().coerceIn(0f, 1f))
    }

    /** 按 (rate, channels) 建 AudioTrack；参数变了就重建（换 lane 才会发生）。 */
    private fun ensureTrack(rate: Int, channels: Int): AudioTrack? {
        val mask = if (channels >= 2) AudioFormat.CHANNEL_OUT_STEREO else AudioFormat.CHANNEL_OUT_MONO
        var t = track
        if (t != null && (t.sampleRate != rate || t.channelCount != channels)) {
            try {
                t.stop()
                t.release()
            } catch (_: Exception) {
            }
            t = null
            writtenFrames = 0
        }
        if (t == null) {
            val minBuf = AudioTrack.getMinBufferSize(rate, mask, AudioFormat.ENCODING_PCM_16BIT)
            if (minBuf <= 0) {
                onError("AudioTrack 不支持 ${rate}Hz/${channels}ch")
                return null
            }
            t = try {
                AudioTrack.Builder()
                    .setAudioAttributes(
                        AudioAttributes.Builder()
                            // 默认 USAGE_MEDIA（外放响、媒体音量键）；蓝牙 Hands-Free 时
                            // 改 VOICE_COMMUNICATION，否则停在 A2DP、MCP01 麦选不上。
                            .setUsage(playbackUsage())
                            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                            .build()
                    )
                    .setAudioFormat(
                        AudioFormat.Builder()
                            .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                            .setSampleRate(rate)
                            .setChannelMask(mask)
                            .build()
                    )
                    // 早先是 max(minBuf*4, rate*2*ch) —— 后者在 24k/mono 下正好 1 秒，
                    // 等于每句话都先灌满 1 秒才出第一声（Web 端 WebAudio 只有几十 ms），
                    // 这是「安卓比网页慢」里最容易漏算的一块。改成按时长算，且不低于 minBuf。
                    .setBufferSizeInBytes(bufferBytesFor(rate, channels, minBuf))
                    .setTransferMode(AudioTrack.MODE_STREAM)
                    .build()
            } catch (e: Exception) {
                onError("AudioTrack 创建失败：${e.message}")
                return null
            }
            track = t
            trackRate = rate
            trackChannels = channels
            t.setVolume(volumeFactor())       // 新音轨也继承当前 duck 状态
        }
        return t
    }

    private fun volumeFactor(): Float = if (ducked) FocusPolicy.DUCK_VOLUME else 1f

    /** 焦点被压低 / 复原：立刻作用到当前音轨与后续新音轨（不暂停、不停播）。 */
    fun setDuck(on: Boolean) {
        ducked = on
        val v = volumeFactor()
        try {
            track?.setVolume(v)
        } catch (_: Exception) {
            // 音轨刚好被释放：新音轨创建时会按 ducked 重新取值
        }
        try {
            oneShot?.setVolume(v, v)
        } catch (_: Exception) {
        }
    }

    /**
     * 整句 mp3（一句一片）→ `MediaPlayer` 一次性播放，**阻塞到播完**（保持句子顺序）。
     *
     * 为什么不用 [Mp3Decoder]：2026-11-02 真机日志显示，手工把整句 mp3 的字节分片喂给
     * `MediaCodec` 会直接抛 `Pending dequeue output buffer request cancelled`，一句都放不出。
     * 系统 `MediaPlayer` 走的是「解容器 + 正确帧对齐 + 自带 AudioTrack」的标准路径，
     * 对 mp3 容器（含 LAME/ID3 之类元数据）兼容性最好。
     *
     * 失败才退回 `MediaCodec`（只在设备 MediaPlayer 也坏时才走到），并汇报排空，
     * 保证会话不会因为「没声音」而卡死在出声期。
     */
    private fun playWholeMp3(item: EncodedItem) {
        val epoch = cutSeq          // 本句开始时的打断世代：变了就说明被打断了
        val p = try {
            MediaPlayer()
        } catch (e: Exception) {
            onError("mp3 播放器创建失败：${e.javaClass.simpleName}: ${e.message}")
            if (epoch == cutSeq) decoder.feed(item.data, item.last)
            reportIfIdle()
            return
        }
        oneShot = p
        val done = CountDownLatch(1)
        try {
            p.setAudioAttributes(
                AudioAttributes.Builder()
                    .setUsage(playbackUsage())
                    .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                    .build()
            )
            // 播完/出错靠回调解锁；回调派发用的是主线程 Looper（MediaPlayer 自带兜底），
            // 这里只阻塞等待，不自己轮询 isPlaying（个别 ROM 上 isPlaying 会瞬时为 false）。
            p.setOnCompletionListener { done.countDown() }
            p.setOnErrorListener { _, what, extra ->
                onError("mp3 播放失败 what=$what extra=$extra")
                done.countDown()
                true
            }
            p.setDataSource(ByteArrayMediaSource(item.data))
            p.prepare()
            p.setVolume(volumeFactor(), volumeFactor())   // 被 duck 时按 50% 播，不暂停
            if (epoch != cutSeq) return
            p.start()
            onPlayingStart?.invoke()
            // 超时上限 = 时长 + 800ms（时长为 -1 说明这设备没解析出来，给 20s 兜底：
            // 一句 TTS 远到不了 20s，卡再久就是「第二轮没反应」，宁可提前收尾）；
            // 打断（cutSeq 变了）每 50ms 内就能退出，不挡后续句子
            val durMs = p.duration
            val capMs = if (durMs > 0) durMs.toLong() + 800L else 20_000L
            val deadline = playClockNow() + capMs
            while (epoch == cutSeq && playClockNow() < deadline) {
                if (done.await(50, TimeUnit.MILLISECONDS)) break
            }
        } catch (e: Exception) {
            onError("mp3 播放失败：${e.javaClass.simpleName}: ${e.message}")
            // 兜底：整句再交给 MediaCodec 分片解码（万一只是 MediaPlayer 这条不通）
            if (epoch == cutSeq) decoder.feed(item.data, item.last)
        } finally {
            oneShot = null
            try {
                p.stop()
            } catch (_: Exception) {
            }
            try {
                p.release()
            } catch (_: Exception) {
            }
        }
        if (epoch == cutSeq) reportIfIdle()
    }

    /** 队列空且没有分片在路上 → 汇报排空（去抖、去重都在上层/本类已有的标记里）。 */
    private fun reportIfIdle() {
        if (receiving) return
        val empty = synchronized(lock) { queue.isEmpty() }
        if (empty && !emptyReported) {
            emptyReported = true
            onQueueEmpty()
        }
    }

    /** 队列空且已写到播放头的都播完了 → 回报上层（去抖由上层负责）。 */
    private fun checkDrained() {
        if (receiving) return
        if (writtenFrames <= 0) return
        // 队列里还有没写的片子时，`head >= written` 必然成立（written 只算已写入的），
        // 不判空就会在暂停/恢复的瞬间误报「播完」（2026-11-13 A2 修）。
        if (synchronized(lock) { queue.isNotEmpty() }) return
        val t = track ?: return
        if (t.playState != AudioTrack.PLAYSTATE_PLAYING) return
        if (t.playbackHeadPosition >= writtenFrames && !emptyReported) {
            emptyReported = true
            onQueueEmpty()
        }
    }
}
