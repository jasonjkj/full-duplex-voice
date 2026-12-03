package com.zhiqiu.voice

import android.os.Handler
import android.os.Looper
import com.zhiqiu.voice.audio.AudioRouteController
import com.zhiqiu.voice.audio.MicCapture
import com.zhiqiu.voice.audio.PcmPlayer
import com.zhiqiu.voice.audio.PlaybackUsage
import com.zhiqiu.voice.shared.diagnostics.VoiceLog
import com.zhiqiu.voice.common.backoff.ReconnectPolicy
import com.zhiqiu.voice.domain.call.PlaybackHold
import com.zhiqiu.voice.domain.overrides.ActiveOverrides
import com.zhiqiu.voice.domain.overrides.OverrideMenu
import com.zhiqiu.voice.domain.overrides.SlotFailure
import com.zhiqiu.voice.domain.session.SessionKey
import com.zhiqiu.voice.net.VoiceSocket
import com.zhiqiu.voice.protocol.ClientMsgs
import com.zhiqiu.voice.protocol.DownlinkFrame
import com.zhiqiu.voice.protocol.MediaAssembler
import com.zhiqiu.voice.protocol.ServerEvent
import com.zhiqiu.voice.protocol.ServerEvents
import com.zhiqiu.voice.protocol.Wire
import com.zhiqiu.voice.shared.status.DisconnectReason
import com.zhiqiu.voice.shared.status.reasonFromClose
import com.zhiqiu.voice.shared.status.reasonFromFailure

/**
 * 会话大脑：把 socket / mic / player 串成一条全双工链路（`web/src/voice.ts` 的原生复刻）。
 *
 * 三条纪律：
 *  1. **客户端保持 dumb**：打断策略/阈值一律听 `ready` 下发的，这里只执行不发明。
 *  2. **gen 世代作废**：`gen` 落后的音频帧直接丢；`interrupt` 到就停播并抬 currentGen。
 *  3. **出声期真源在客户端**：队列排空才回报 `playback_done`，服务端据此离开出声期。
 *     流式分片期（`last=false`）不算排空，不回报。
 *
 * 断连纪律（2026-11-01 事故后加的，见 docs/pitfalls.md）：
 *  - **首帧必须是 hello**：握手完成前（`handshakeSent=false`）除 hello 以外任何帧
 *    都不许发 —— 包括 ping / playback_done / barge_in / 麦克风帧。OkHttp 会把
 *    未 open 时 send 的帧排队，排在第一位的就成了服务端看到的首帧。
 *  - **自动重连有上限**：指数退避封顶 30s，连续 10 次失败即停（约 3 分钟），
 *    提示用户手动重连；用户手动断开 / 鉴权失败 / fatal 错误则立即停。
 *    WS open ≠ 连上，`ready` 才算连上。
 *
 * 所有 UI 回调都 post 到主线程（`Ui` 密封类），调用方不必自己切线程。
 */
class VoiceEngine(
    private val onUi: (Ui) -> Unit,
    private val route: AudioRouteController,
) {
    init {
        route.onResolved = { intent ->
            player?.setCommunicationPlayback(
                intent.playbackUsage == PlaybackUsage.VOICE_COMMUNICATION
            )
        }
    }

    sealed class Ui {
        data class State(val v: String) : Ui()
        /** 「听」档预热：主界面据此显示「加载中 · 约 N 秒」；state=ready 收提示。 */
        data class Warming(val component: String?, val state: String?, val etaMs: Long?) : Ui()
        data class Meta(
            val text: String,
            val llmProvider: String? = null,
            val bargeMode: String? = null,
            /** 「听」实际生效的 provider（对话页状态行判断是否偏离默认用）。 */
            val asrProvider: String? = null,
            /** 服务端下发的打断关键词（设置页那行说明用；老服务端 = 空）。 */
            val bargeKeywords: List<String> = emptyList()
        ) : Ui()
        data class Log(val text: String, val isErr: Boolean = false) : Ui()
        data class User(val text: String, val final: Boolean = true) : Ui()
        data class AiDelta(val text: String) : Ui()
        /** 第 i 句原文（服务端在该句首帧同时下发）。 */
        data class Sentence(val i: Int, val text: String) : Ui()
        /** 第 i 句真正开播；-1 = 播完，清高亮。 */
        data class SentenceSpeaking(val i: Int) : Ui()
        /** 服务端判定的一次打断（barge-in）：给被截断的回复打视觉标记用。 */
        data object Interrupted : Ui()
        data class AiDone(val text: String, val displayText: String? = null) : Ui()
        /** 服务端按微信同款 MEDIA: 推下来的图片或视频（字节已拼齐）。 */
        data class InboundMedia(
            val kind: String,
            val mime: String,
            val name: String,
            val bytes: ByteArray
        ) : Ui()
    data class Level(val rms: Float) : Ui()
    /** 知秋说话时的播放电平 0..1（节流 100ms）：只给界面画声波用。 */
    data class PlayLevel(val rms: Float) : Ui()
    data class Connected(val ok: Boolean, val reason: DisconnectReason? = null) : Ui()
    /** 建链中（含自动重连等待）：`attempt` 0=首次，>0=第 N 次重连。 */
    data class Connecting(val attempt: Int) : Ui()
    /** 播放链路「从静默转为出声」：给上层记「首声」耗时 / 停掉等待提示音用。 */
    data object AiAudio : Ui()
    /**
     * 服务端签发的会话 id（`ready` 握手 / reset 换代回执都会带；可能与本地生成的不同，
     * 以服务端为准）。上层据此写回**发起本次连接**的那条会话并落盘。
     */
    data class SessionId(val id: String?) : Ui()
    /**
     * 通话已结束（用户挂断 / 麦克风被别的应用占走）。
     * 界面据此把「通话中」收回：藏掉「打断」、状态条不再报聆听中/说话中。
     * 连接（WS）不受影响，下次点电话键还能立刻接通。
     */
    data object Hangup : Ui()
    /**
     * 麦克风/音频资源占用：`owner` = `self`（本 App 在用）/ `other`（被别的 App 占用，
     * 我们已闭麦让路）/ `none`（关着）。界面据此点亮状态条的占用灯。
     */
    data class AudioRes(val owner: String, val text: String) : Ui()
    /** ready 回显的槽位菜单 + 本连接实际生效值：设置页/对话页据此渲染（真源在服务端）。 */
    data class Overrides(
        val menu: OverrideMenu,
        val active: ActiveOverrides
    ) : Ui()
    /**
     * 用户选中的档位装配失败（`error.code` = asr/tts/llm）：
     * 服务端**不换档**（可能是有额度/付费的一档），由界面弹一次提示框请用户手动切。
     */
    data class SlotFailed(val component: String, val text: String) : Ui()
}

    private val main = Handler(Looper.getMainLooper())

    private fun ui(v: Ui) {
        main.post { onUi(v) }
    }

    /** 写日志页 + 维持原有「错误弹一次 toast」行为。 */
    private fun log(text: String, err: Boolean = false) {
        VoiceLog.log(text, err)
        // 真机排障：镜像到 logcat（adb logcat -s ZhiqiuVoice），
        // 日志页只有 500 条且会随进程消失，出事后要能离线抓完整时间线。
        if (err) android.util.Log.e(LOG_TAG, text) else android.util.Log.i(LOG_TAG, text)
        ui(Ui.Log(text, err))
    }

    /**
     * 高频路径专用节流日志（同一 key 1s 内只落一条）。
     *
     * 逐帧丢弃 / 每 100ms 一次的裁决若照常写，会把 500 条日志环冲干净 ——
     * 现场要看的「为什么没声音」反而被淹没。`VoiceLog` 自带的去重是「整句相同」，
     * 携带 gen/水位这类变化值的行去不掉，所以这里按 key 再压一层。
     */
    private val lastThrottle = java.util.concurrent.ConcurrentHashMap<String, Long>()
    private fun logThrottled(key: String, text: String) {
        val now = System.currentTimeMillis()
        if (now - (lastThrottle[key] ?: 0L) < 1000L) return
        lastThrottle[key] = now
        log(text)
    }

    @Volatile private var socket: VoiceSocket? = null
    private var mic: MicCapture? = null
    private var player: PcmPlayer? = null
    /** 二期-4：服务端下发的暂停态（冻结播放、压住 playback_done 上报）。 */
    @Volatile private var playbackPaused = false
    // 误打断续播：interrupt(retain_ms>0) 起窗，resume / 新世代音频 / 超时三选一收口。
    private val playbackHold = PlaybackHold()

    /** 握手封口 / gen 作废 / 播完回报 / 能量打断。设备操作留在本类。 */
    private val clock = DuplexClock()
    /** 图片/视频分片。打断或重连时丢掉没拼完的。 */
    private val mediaRx = MediaAssembler()

    @Volatile private var micWanted = false
    /**
     * 通话是否在通话中（电话语义）：只有**挂断**才置 false。
     * 切页/切后台/熄屏只是暂时让出麦克风（`setMic(false)` 不改它），
     * 这样后台仍能继续听知秋说完；挂断后服务端再推音频一律丢弃、绝不回放。
     */
    @Volatile private var callActive = false
    /** 通话暂停中（麦克风被别的应用占走，焦点丢了）：通话没挂，但没有麦克风/不回放。 */
    @Volatile private var callSuspended = false
    /** 收尾清单已跑过（幂等：重复挂断/「暂停→挂断」不重复发 cancel）。开麦或新连接即复位。 */
    @Volatile private var callRuntimeStopped = false
    @Volatile private var userClosed = false
    private var retrying = false        // 当前这次 connect 是重连内部触发的（别把重连计数清掉）
    @Volatile private var retryScheduled = false  // 已排了一次重连：同一断线事件不许排第二次
    @Volatile private var socketSerial = 0        // 每次建链 +1：旧 socket 迟到的回调一律作废
    private var lastUrl = ""
    private var lastToken: String? = null
    private var lastSessionId: String? = null
    private var lastHistory: List<Pair<String, String>>? = null
    private var lastOverrides: Map<String, Any?>? = null
    private var lastLevelAt = 0L
    /** 已记过「播放首声」的世代（同 gen 只记一次，句间空档不重复刷日志）。 */
    @Volatile private var firstAudioGen = -1
    private var lastWarmingComp = ""
    private var lastWarmingAt = 0L

    private val reconnect = ReconnectPolicy()
    private var pingRunnable: Runnable? = null
    private var retryRunnable: Runnable? = null

    /** 下行缓冲（毫秒）。设置里「低延迟/稳当」切换时改这里，下一句生效。 */
    var playbackBufferMs: Int = PcmPlayer.DEFAULT_BUFFER_MS

    /**
     * 建链。`sessionId` + `history` 是**会话恢复**（服务端不存历史，客户端每次带回来）：
     * 传了 → 服务端沿用该 id 并把历史灌进 LLM 上下文；不传 → 服务端自建会话（老行为）。
     */
    fun connect(url: String, token: String?, sessionId: String? = lastSessionId,
                history: List<Pair<String, String>>? = lastHistory,
                overrides: Map<String, Any?>? = lastOverrides) {
        userClosed = false
        if (!retrying) reconnect.reset()   // 手动建链重置节奏；重连内部不清
        lastUrl = url
        lastToken = token
        lastSessionId = sessionId
        lastHistory = history
        lastOverrides = overrides
        retryScheduled = false
        // 每次建链都是**服务端新建 Session**（`Session.gen` 从 0 起，restore 只恢复
        // id/history、不恢复 gen）。若这里不复位，重连后 currentGen 还停在上一代，
        // 新会话所有音频帧都会被 `frame.gen < currentGen` 丢掉 → 完全没声音、
        // 队列永不写入 → 永不回报 playback_done → 服务端卡出声期 30s（线上实测）。
        clock.onConnect()
        firstAudioGen = -1          // 新会话从 0 代起：上一轮的「首声已记」不能挡住这一轮
        mediaRx.clear()
        callRuntimeStopped = false   // 新连接：收尾幂等标记复位（上一次挂断不影响这次）
        socketSerial++
        val serial = socketSerial
        ui(Ui.Connecting(if (retrying) reconnect.attempts else 0))
        socket?.close()
        player?.release()
        player = PcmPlayer(
            onQueueEmpty = { if (clock.onQueueDrained()) schedulePlaybackDone() },
            onError = { msg -> log("播放：$msg", true) },
            bufferMs = playbackBufferMs,
            onPlayingStart = {
                // 「首声」一行：与「回报 playback_done」配对，一轮回答的首尾都能在日志里量出来。
                // 同一 gen 只记一次（句间空档会反复触发），不是每句都刷。
                if (firstAudioGen != clock.currentGen) {
                    firstAudioGen = clock.currentGen
                    log("播放首声 gen=${clock.currentGen}")
                }
                ui(Ui.AiAudio)
            },
            onSentenceStart = { i -> ui(Ui.SentenceSpeaking(i)) },
            onPlayLevel = { rms -> ui(Ui.PlayLevel(rms)) }
        )
        // 重连新建播放器时带上当前路由（通话中插拔蓝牙可能已裁决过）。
        route.currentIntent()?.let { intent ->
            player?.setCommunicationPlayback(
                intent.playbackUsage == PlaybackUsage.VOICE_COMMUNICATION
            )
        }
        var sockRef: VoiceSocket? = null
        val sock = VoiceSocket(object : VoiceSocket.Listener {
            override fun onOpen() {
                if (serial != socketSerial) return
                val s = sockRef ?: return          // connect 在赋值之后才调，正常走不到这里
                // 只清「已排重连」标记：**不能在这里清重连计数** ——
                // WS 101 成功但握手被服务端拒（如首帧不是 hello）时，socket 照样 open，
                // 清计数会让重连永远「成功一次就归零」（线上实测）。
                retryScheduled = false
                val sent = s.send(
                    ClientMsgs.hello(listOf("pcm", "mp3"), sessionId, history, overrides)
                )
                clock.onHelloSent(sent)
                if (sent) log("服务已连接 ${safeUrl(url)}，握手已发")
                else log("服务已连接但 hello 未发出（socket 未就绪）", true)
            }

            override fun onText(text: String) {
                if (serial != socketSerial) return
                val ev = ServerEvents.parse(text) ?: return
                handleEvent(ev)
            }

            override fun onBinary(bytes: ByteArray) {
                if (serial != socketSerial) return
                handleDownlink(bytes)
            }

            override fun onFailure(msg: String) {
                if (serial != socketSerial) return
                clock.onLinkDown()
                ui(Ui.Connected(false, reasonFromFailure(msg)))
                // 第一次失败弹一次提示；后续静默重试，日志页里都留着
                if (reconnect.attempts == 0) log("服务连接失败：$msg", true)
                else log("服务连接失败：$msg")
                maybeReconnect()
            }

            override fun onClosed(code: Int, reason: String) {
                if (serial != socketSerial) return
                clock.onLinkDown()
                ui(Ui.Connected(false, reasonFromClose(code)))
                if (code == Wire.WS_CLOSE_UNAUTHORIZED) {
                    log("鉴权失败（4401）：检查 token", true)
                    userClosed = true
                } else {
                    log("服务断开 code=$code ${reason.ifBlank { "Socket closed" }}")
                }
                maybeReconnect()
            }
        })
        sockRef = sock
        socket = sock
        sock.connect(url, token)
        startPing()
    }

    /**
     * 断线重连：指数退避 1/2/4/8/16/30s，**连续 10 次到顶就停**（2026-11-19 恢复上限）——
     * 局域网用户出门断网时，无限 30s 重连只在后台空转耗电。
     * 熄火不是永久放弃：网络恢复/回前台（[retryNow]）、用户手动重连都会清零次数重新开始，
     * 「Wi-Fi 一断就能自愈」仍然成立。这几种情况立即停（无条件，与次数无关）：
     * 用户手动断开、鉴权失败(4401)、服务端 fatal 错误。
     */
    private fun maybeReconnect() {
        if (userClosed || retryScheduled) return
        val delayMs = reconnect.nextDelayMs()
        if (delayMs == null) {
            // 到顶：自动链熄灭，界面落回离线并说明原因，等网络恢复/回前台/手动点「重连」
            log("自动重连已达 ${reconnect.maxAttempts} 次上限，停止自动重连")
            ui(Ui.Connected(false, DisconnectReason.RETRY_EXHAUSTED))
            return
        }
        retryScheduled = true
        log("第 ${reconnect.attempts} 次自动重连，${delayMs / 1000}s 后")
        // 退避等待期也要让界面知道「在重连第 N 次」，不能只留一个红点
        ui(Ui.Connecting(reconnect.attempts))
        val r = Runnable {
            retryRunnable = null
            retryScheduled = false
            if (userClosed) return@Runnable
            retrying = true
            try {
                connect(lastUrl, lastToken)
            } finally {
                retrying = false
            }
        }
        retryRunnable = r
        main.postDelayed(r, delayMs)
    }

    /**
     * 网络恢复 / 回前台 / 到顶熄火后：清零退避次数并**立刻**发起建链。
     * 只在「确实断着、用户没关」时生效：没在等退避、次数也没到顶就什么都不做。
     */
    fun retryNow() {
        if (userClosed) return                       // 用户已关：不该重连
        if (!retryScheduled && !reconnect.exhausted) return   // 没在等退避且没到顶 = 不该重连
        reconnect.reset()
        retryScheduled = false
        retryRunnable?.let { main.removeCallbacks(it) }
        retryRunnable = null
        retrying = true
        try {
            connect(lastUrl, lastToken)
        } finally {
            retrying = false
        }
    }

    fun disconnect() {
        userClosed = true
        callActive = false
        playbackPaused = false          // 二期-4：断开即清暂停态，否则下一轮永不报 playback_done
        clock.onLinkDown()
        retryScheduled = false
        retryRunnable?.let { main.removeCallbacks(it) }
        retryRunnable = null
        pingRunnable?.let { main.removeCallbacks(it) }
        pingRunnable = null
        stopMic()
        socket?.close()
        socket = null
        player?.release()
        player = null
        mediaRx.clear()   // 手动断开：半截媒体桶立刻释放，不等 TTL
        log("已手动断开服务")
        ui(Ui.Connected(false))
        ui(Ui.State("idle"))
    }

    /** 应用层心跳：只保留一条循环，重连不会累积出 N 条 ping 循环。 */
    private fun startPing() {
        pingRunnable?.let { main.removeCallbacks(it) }
        val r = object : Runnable {
            override fun run() {
                if (userClosed) return
                // 握手没完成不许发：ping 抢在 hello 前面就是 protocol fatal
                if (clock.allow(DuplexClock.Outbound.PING)) {
                    socket?.send(ClientMsgs.ping(System.currentTimeMillis()))
                }
                // 媒体分片 TTL 清扫搭这趟心跳：半截桶若再没有后续分片，push 里的顺带清扫
                // 永远等不到下一次调用。最坏占用 ≈ TTL(8s) + 一个心跳周期(20s) ≈ 28s。
                mediaRx.sweep()
                main.postDelayed(this, Wire.PING_INTERVAL_MS)
            }
        }
        pingRunnable = r
        main.postDelayed(r, Wire.PING_INTERVAL_MS)
    }

    /** 控制帧统一出口：没握手成功一律丢（首帧必须是 hello）。 */
    private fun sendCtl(json: String, kind: DuplexClock.Outbound): Boolean {
        if (!clock.allow(kind)) return false
        return socket?.send(json) ?: false
    }

    fun setMic(on: Boolean) {
        if (on) {
            callActive = true      // 接通 = 通话开始；关闭只代表「这次不收音」，不等于挂断
            callSuspended = false  // 开麦即认为已从暂停恢复
            callRuntimeStopped = false   // 新一轮通话：收尾清单重新算「没跑过」
        }
        micWanted = on
        // 临时让出麦克风（切页/切后台/手动关麦）时通话仍算进行中：保留通话通道与焦点，
        // 只停采集，否则播放路由被拆回听筒，声音会变小甚至断一下。
        if (on) startMic() else stopMic(keepCallRoute = callActive)
    }

    /** 通话是否仍在进行（只有挂断才置 false；切页让出麦克风不算）。 */
    fun isCallActive(): Boolean = callActive

    /** 系统 duck（导航/通知压音量）：只降播放音量，不停麦、不暂停（D11）。 */
    fun setDuck(on: Boolean) = player?.setDuck(on)

    /**
     * 挂断（电话语义）：停麦 + 立刻停播（含已排队/还在路上的音频）+ 通知服务端取消在途轮次。
     * 连接保持 —— 挂断不等于断开服务，下次点电话键还能立刻接上。
     *
     * 只掐麦克风的老做法会让「已经收进来的 TTS」继续播完（实测表现为
     * 「挂断了还在念、打断按钮还挂着、状态条还报聆听中」），这里一并收干净。
     */
    fun hangup() {
        val wasActive = callActive
        callActive = false
        callSuspended = false
        micWanted = false
        val repeated = stopCallRuntime()
        // 现场取证：三层收尾各自一行（这一行是 Engine 层，说明本地停了什么、cancel 有没有重复发）
        log("通话收尾 | 输入: 层=Engine 触发=挂断 通话中=$wasActive | 结论: 停麦/停播/清队列/撤播完定时器" +
            (if (repeated) "/跳过重复cancel" else "/发cancel") +
            " | 原因: " + (if (wasActive) "用户或引擎结束通话" else "未通话时重复挂断"))
        ui(Ui.Hangup)
    }

    /**
     * 通话**暂停**（不是挂断）：麦克风被别的应用拿走 / 焦点暂时丢失。
     * 停麦 + 停播 + 让服务端取消在途轮次；`callActive` 保持，焦点回来直接开麦续上，
     * 不用用户重新拨号（与 Android 官方焦点指南、火山语音 SDK 的「暂停-恢复」口径一致）。
     */
    fun suspendCall() {
        callSuspended = true
        micWanted = false
        val repeated = stopCallRuntime()
        log("通话收尾 | 输入: 层=Engine 触发=暂停 通话中=$callActive | 结论: 停麦/停播/清队列/撤播完定时器" +
            (if (repeated) "/跳过重复cancel" else "/发cancel") + " | 原因: 焦点丢失，等恢复后自动续上")
    }

    /**
     * 通话收尾的**共同清单**（挂断与暂停共用）：停麦 → 停播（含已排队/还在路上的音频）→
     * 丢半截媒体 → 撤掉「播完回报」延时 → 通知服务端取消在途轮次。
     *
     * 顺序与原实现逐字一致；只加幂等：已经收过一次就不再重复发 cancel
     * （「暂停 → 挂断」或连点挂断都会走到这里第二遍）。
     *
     * @return true = 本次命中幂等（cancel 没重复发），仅供决策日志区分。
     */
    private fun stopCallRuntime(): Boolean {
        stopMic()
        player?.stopAll()
        mediaRx.clear()
        main.removeCallbacks(doneRunnable)
        main.removeCallbacks(dropHeldRunnable)
        playbackHold.onTimeout()
        playbackPaused = false
        val repeated = callRuntimeStopped
        if (!repeated) sendCtl(ClientMsgs.bargeIn(), DuplexClock.Outbound.BARGE_IN)
        callRuntimeStopped = true
        return repeated
    }

    private fun startMic() {
        if (mic?.isRunning == true) return
        // 开麦前先按档位切通道：AudioRecord 建好后再切，AEC 拿不到参考信号。
        // 临时让出麦克风后通道还在，不必重复 enterCall（重复调用会被忽略并记一条误报错误）。
        if (!route.isInCall()) route.enterCall()
        mic = MicCapture(
            onFrame = { bytes, rms -> onMicFrame(bytes, rms) },
            onError = { msg -> log("采集：$msg", true) }
        )
        if (mic?.start() != true) {
            mic = null
            // 麦克风真的打不开 = 这通电话没法沟通（权限被收回 / 设备被独占）：
            // 按电话语义直接挂断并报错，别留一个「通话中」但永远录不到音的假界面
            log("麦克风启动失败，无法通话，已挂断", true)
            hangup()
        } else {
            // 采集已建好：force_aec 打开时按本路 session 建 AEC（失败只记日志，不阻断通话）
            route.attachAec(mic?.audioSessionId ?: 0)
        }
    }

    /**
     * 停麦的唯一出口：先处置音频通道（释放 AEC / 必要时复位 mode），再释放采集。
     *
     * @param keepCallRoute true = 通话仍在，只是这次不收音：只 detach AEC，保留 mode/免提/通信设备，
     *   避免切页时播放路由被拆回听筒导致声音变小；挂断 / 暂停 / 断开才整条退出。
     */
    private fun stopMic(keepCallRoute: Boolean = false) {
        // 顺序：效果器要作用在仍存活的 session 上，先退通道再停 AudioRecord，避免对已释放 session 操作。
        if (keepCallRoute) route.detachAec() else route.exitCall()
        mic?.stop()
        mic = null
    }

    private fun onMicFrame(bytes: ByteArray, rms: Float) {
        // 握手前不许推音频：服务端只认 hello 为首帧，抢跑会直接判 protocol 错误并断开
        if (!clock.allow(DuplexClock.Outbound.MIC)) return
        socket?.send(bytes)
        val now = System.currentTimeMillis()
        if (now - lastLevelAt > 100) {
            lastLevelAt = now
            ui(Ui.Level(rms))
        }
        // energy 模式：连续够帧 → 本地先掐播（听感零延迟）再通知服务端。
        // keyword 模式：客户端一律不动，等服务端转写命中关键词后发 interrupt（咳嗽不误伤）。
        if (clock.onMicLevel(rms).fire) {
            player?.stopAll()
            sendCtl(ClientMsgs.bargeIn(), DuplexClock.Outbound.BARGE_IN)
            // 本地先掐播（energy 档）：这条是「它突然不说了」的唯一解释来源
            logThrottled("local-barge", "本地能量打断 rms=${(rms * 100) / 100f}（已停播并上报）")
        }
    }

    fun bargeIn() {
        player?.stopAll()
        sendCtl(ClientMsgs.bargeIn(), DuplexClock.Outbound.BARGE_IN)
    }

    /** 打字输入：直接进 LLM（服务端跳过 ASR），与语音走同一条 turn 流水线。 */
    fun sendText(content: String): Boolean =
        sendCtl(ClientMsgs.text(content), DuplexClock.Outbound.TEXT)

    /**
     * 文件音频（已解码为 16k mono s16le）一次性上行：
     * 先闭麦防混音 → 逐帧推 PCM → `flush` 强制服务端收句（文件没有「静音判停」）→ 恢复开麦。
     */
    fun sendAudioBurst(pcm16k: ByteArray) {
        if (!clock.allow(DuplexClock.Outbound.FLUSH)) {
            log("服务未连接，音频文件未发送", true)
            return
        }
        val s = socket ?: return
        val wasMic = micWanted
        if (wasMic) setMic(false)
        var i = 0
        while (i < pcm16k.size) {
            s.send(pcm16k.copyOfRange(i, minOf(i + Wire.FRAME_BYTES, pcm16k.size)))
            i += Wire.FRAME_BYTES
        }
        s.send(ClientMsgs.flush())
        if (wasMic) setMic(true)
    }

    fun reset() {
        player?.stopAll()
        if (sendCtl(ClientMsgs.reset(), DuplexClock.Outbound.RESET)) log("已重置（打断 + 清历史）")
        else log("服务未连接，重置未发送", true)
    }

    // --------------------------------------------------------------- S→C 事件
    private fun handleEvent(ev: ServerEvent) {
        when (ev) {
            is ServerEvent.Ready -> {
                reconnect.reset()           // 握手真成功才算「连上了」
                retryScheduled = false
                playbackPaused = false      // 新会话从干净状态起，绝不继承上一轮的暂停
                // 采纳服务端签发的会话键：reset 换键后自动重连必须带新的，
                // 否则又按旧键接回同一条（可能已被污染的）上游链。
                // 规则与 reset 回执共用 [SessionKey.adopt]：非空才采纳，**没下发不清空**。
                lastSessionId = SessionKey.adopt(lastSessionId, ev.sessionId)
                clock.onReady(ev.bargeMode, ev.bargeInRms, ev.turnFinal)
                val parts = mutableListOf("session=" + (ev.sessionId ?: "-"))
                ev.asrState?.let { parts.add("asr:$it") }
                ev.llmProvider?.let { parts.add("llm:$it/" + (ev.llmModel ?: "?")) }
                if (ev.ttsChain.isNotEmpty()) parts.add("tts:" + ev.ttsChain.joinToString(","))
                ui(Ui.Meta(parts.joinToString(" · "), ev.llmProvider, ev.bargeMode,
                    ev.asrProvider, ev.bargeKeywords))
                ui(Ui.Connected(true))
                ui(Ui.SessionId(ev.sessionId))
                ui(Ui.Overrides(ev.overrideMenu, ev.activeOverrides))
                ui(Ui.State("idle"))
                log("已就绪 protocol=${ev.protocol} barge=${clock.bargeMode} · "
                        + parts.joinToString(" · "))
                // asr 预热失败 ≠ 预热中：状态机会在 listening/transcribing 空转、永远不进
                // thinking，界面看着像「卡死」。必须红字挑明，别让用户猜（2026-11-01 实测）。
                if (ev.asrState == "failed") {
                    log("语音识别不可用（服务端 ASR 预热失败）：说话不会被识别，请重启语音服务", true)
                }
                // handleEvent 跑在 OkHttp 线程；开麦会碰 AudioManager（与主线程的停麦/挂断互斥），
                // 必须切回主线程，否则 enterCall/exitCall 可能乱序，把全局 mode 卡在通话态。
                // 入队后主线程可能已挂断/断开：执行前必须复检，别把已关的麦又打开。
                if (micWanted) main.post { if (micWanted && !userClosed) startMic() }
            }
            is ServerEvent.Warming -> {
                // 重连风暴期同一组件的「预热中」会刷屏：5s 内同内容只留一条
                val comp = ev.component ?: "asr"
                val now = System.currentTimeMillis()
                if (comp != lastWarmingComp || now - lastWarmingAt > WARMING_DEDUPE_MS) {
                    lastWarmingComp = comp
                    lastWarmingAt = now
                    log("预热中：$comp，期间语音不入识别")
                }
                // UI 帧不节流：state=ready 那条必须送到，否则「加载中」提示挂着不散
                ui(Ui.Warming(ev.component, ev.state, ev.etaMs))
            }
            is ServerEvent.State -> {
                // reset = 换新会话：服务端此刻换了键，必须当场采纳并通知上层落盘；
                // 不采纳的话下一次自动重连仍带旧键（Gateway 侧还挂在旧 conversation 上）。
                // 与 ready 共用同一条规则：**没下发 session_id 时本地已有的键保持不变**。
                val adopted = SessionKey.adopt(lastSessionId, ev.sessionId)
                if (adopted != lastSessionId) {
                    lastSessionId = adopted
                    ui(Ui.SessionId(adopted))
                }
                VoiceLog.log("状态 ${ev.v}")
                ui(Ui.State(ev.v))
            }
            is ServerEvent.Transcript -> ui(Ui.User(ev.text ?: "", ev.isFinal))
            is ServerEvent.Delta -> ev.text?.let { ui(Ui.AiDelta(it)) }
            is ServerEvent.Sentence -> {
                val t = ev.text
                if (ev.i >= 0 && !t.isNullOrBlank()) ui(Ui.Sentence(ev.i, t))
            }
            is ServerEvent.AudioPause -> {
                // 旧世代的暂停迟到（比如打断已经换了 gen）不许冻住新一轮。
                if (ev.gen < clock.currentGen) {
                    log("忽略过期暂停 gen=${ev.gen}（当前 ${clock.currentGen}）")
                } else {
                    // 二期-4：先冻住播放（AudioTrack 停在断点），裁决窗内不出声也不丢缓冲
                    playbackPaused = true
                    main.removeCallbacks(doneRunnable)
                    player?.pause()
                    log("暂停播放 gen=${ev.gen}（等待裁决）水位=${player?.backlog() ?: "-"}")
                }
            }
            is ServerEvent.AudioResume -> {
                // 旧世代的恢复迟到：不许清掉新一轮的暂停标记，也不许补排 playback_done。
                if (ev.gen < clock.currentGen || !playbackPaused) {
                    log("忽略无效恢复 gen=${ev.gen}（当前 ${clock.currentGen} 暂停中=$playbackPaused）")
                } else {
                    // 误判成立：从断点接着播（保留窗口收口）
                    if (playbackHold.onResume()) main.removeCallbacks(dropHeldRunnable)
                    playbackPaused = false
                    player?.resume()
                    schedulePlaybackDone()
                    log("恢复播放 gen=${ev.gen} 水位=${player?.backlog() ?: "-"}")
                }
            }
            is ServerEvent.Interrupt -> {
                clock.onInterrupt(ev.gen)
                mediaRx.clear()
                main.removeCallbacks(dropHeldRunnable)
                if (playbackHold.onInterrupt(ev.retainMs)) {
                    // 误打断续播：保留队列、只冻播放；2s 内服务端 resume 就接着播。
                    playbackPaused = true
                    player?.hold()
                    main.postDelayed(dropHeldRunnable, playbackHold.retainMs)
                    log("服务端打断 gen=${ev.gen}（保留未播音频 ${ev.retainMs}ms）")
                } else {
                    playbackPaused = false
                    player?.stopAll()
                    log("服务端打断 gen=${ev.gen}（已停播）")
                }
                // 「它说到一半突然停」必须能在日志里找到是服务端判的打断（而不是断线/播放故障）
                // 停播之外还要让界面知道「这条被打断过」，否则用户事后看不出哪句没听完
                ui(Ui.Interrupted)
            }
            is ServerEvent.Done -> {
                clock.onDone(ev.gen)
                ui(Ui.AiDone(ev.text ?: "", ev.displayText))
            }
            is ServerEvent.TurnFinal -> {
                // 权威出声期定界（P1 根治）：整轮音频下发完毕才发。
                // 事件合流（2026-11-08）：它和「队列排空」是并列的两个事件 —— 谁后到谁补排一次上报，
                // 改前只在排空去抖里检查一次，turn_final 晚到就永不补报，服务端卡到兜底。
                if (clock.onTurnFinal(ev.gen)) schedulePlaybackDone()
            }
            is ServerEvent.MediaAbort -> {
                // 协议只有「按组作废」（gen:seq），没有「全部」语义：只丢这一组已收分片。
                // 丢掉后剩余分片若迟到，也只会开一个新桶、永远凑不齐，不会拼出半张图。
                val dropped = mediaRx.abort(ev.gen, ev.seq)
                log("媒体中止 gen=${ev.gen}:${ev.seq} reason=${ev.reason ?: "-"}" +
                    (if (dropped) "（已丢半截分片）" else "（无在途分片）"))
            }
            is ServerEvent.ServerError -> {
                log("服务端错误 [${ev.code ?: "?"}]：${ev.text ?: ""}", true)
                // 档位装配失败：服务端不替用户换档（可能付费），交给界面弹一次提示框。
                SlotFailure.of(ev.code)?.let { ui(Ui.SlotFailed(it, ev.text ?: "")) }
                // fatal（如 protocol 首帧违规 / 鉴权）是**确定性**失败：重试也不会变好，
                // 继续自动重连只会把窗口刷满 —— 停下，等用户改配置或手动点「连接」。
                if (ev.fatal) userClosed = true
            }
            is ServerEvent.Pong -> Unit
        }
    }

    // --------------------------------------------------------------- 下行帧
    private fun handleDownlink(bytes: ByteArray) {
        val frame = Wire.parseFrame(bytes) ?: return
        if (frame.type == "image" || frame.type == "video") {
            if (frame.gen < clock.currentGen) return
            val done = mediaRx.push(frame) ?: return
            ui(Ui.InboundMedia(done.kind, done.mime, done.name, done.bytes))
            return
        }
        if (frame.type == "audio") handleAudioFrame(frame)
    }

    private fun handleAudioFrame(frame: DownlinkFrame) {
        // 没在通话（挂断了）或通话暂停中：服务端迟到/继续推的音频一律丢弃，绝不回放；
        // 同时按「已播完」回报，别让服务端在出声期空等（兜底 cap 3s + 本轮音频时长）。
        // 必须先 onQueueDrained()：否则 readyToReport() 恒 false，这条回报永远发不出去。
        if (!callActive || callSuspended) {
            if (clock.onQueueDrained()) schedulePlaybackDone()
            // 「挂断/暂停后还在出声音吗」的取证：这里丢帧就是主动丢弃，不是播放故障
            logThrottled("audio-drop",
                "丢弃音频 gen=${frame.gen}（通话中=$callActive 暂停中=$callSuspended），按已播完回报")
            return
        }
        val decision = clock.onAudio(frame.gen, frame.sentence, frame.last)
        if (!decision.accept) {      // 旧世代音频直接丢弃，也不取消播完待报
            logThrottled("audio-old",
                "丢弃音频 gen=${frame.gen} < 当前代 ${clock.currentGen}（旧世代已作废）")
            return
        }
        // 误打断续播的硬约束：新世代音频到达 → 丢掉上一世代的保留队列，防两代叠音
        if (playbackHold.onNewAudio()) {
            main.removeCallbacks(dropHeldRunnable)
            player?.dropHeld()
            playbackPaused = false
            log("新世代音频到达 gen=${frame.gen}（丢弃保留队列）")
        }
        // 新音频到了 → 上一句触发的「播完」待发作废。句间空档不许误报 playback_done：
        // 整句 mp3 现在是「一句播完即排空」，句与句之间有合成空档，不取消就会在
        // 第 1 句播完、第 2 句还没到时提前回报（服务端误判回到 listening）。
        if (decision.cancelPendingDone) main.removeCallbacks(doneRunnable)
        val whole = decision.wholeSentence
        val pcm = Wire.parsePcmMime(frame.mime)
        // 分片没收完期间不算排空，期间不得回报 playback_done（队列瞬时排空是假象）
        player?.setReceiving(decision.stillReceiving)
        if (pcm != null && pcm.isSupported()) {
            player?.enqueue(PcmPlayer.PcmItem(frame.payload, pcm.rate, pcm.channels, frame.sentence))
        } else {
            player?.enqueue(PcmPlayer.EncodedItem(frame.payload, frame.mime, frame.last, whole, frame.sentence))
        }
    }

    /** 排空去抖：100ms 内没新音频进来才回报，防句间空档误报播完。
     * 事件合流（2026-11-08）：它只负责合并抖动，判定由 clock 的两个事件共同给出。 */
    private fun schedulePlaybackDone() {
        main.removeCallbacks(doneRunnable)
        main.postDelayed(doneRunnable, clock.queueDrainedDelayMs())
    }

    /** 误打断续播窗口到期：不等 resume 了，丢掉保留队列（服务端已判静默）。 */
    private val dropHeldRunnable = Runnable {
        if (playbackHold.onTimeout()) {
            playbackPaused = false
            player?.dropHeld()
            log("保留队列到期 gen=${clock.currentGen}（已丢弃未播音频）")
        }
    }

    private val doneRunnable = Runnable {
        // 二期-4：暂停中队列「看起来空了」不成立（声音冻在断点），等 resume 再报
        if (playbackPaused) {
            logThrottled("pd-paused",
                "暂缓回报 playback_done gen=${clock.currentGen}：暂停中（声音冻在断点）")
            return@Runnable
        }
        // 握手断了、用户已断开、本句分片还在路上、排空后又有新音频进来：都不许发 playback_done
        if (clock.allowPlaybackDone(userClosed) && clock.readyToReport()) {
            socket?.send(ClientMsgs.playbackDone(clock.currentGen))
            clock.markPlaybackDoneSent()
            // 「服务端卡在出声期」的对账点：有这条才算客户端认为自己播完了
            log("回报 playback_done gen=${clock.currentGen} 水位=${player?.backlog() ?: "-"}")
            // 播完了，逐句字幕不该还挂在最后一句上
            ui(Ui.SentenceSpeaking(-1))
        } else {
            logThrottled("pd-blocked",
                "未回报 playback_done gen=${clock.currentGen}："
                    + "allow=${clock.allowPlaybackDone(userClosed)} ready=${clock.readyToReport()} "
                    + "水位=${player?.backlog() ?: "-"}")
        }
    }

    fun release() {
        userClosed = true
        callActive = false
        playbackPaused = false
        retryRunnable?.let { main.removeCallbacks(it) }
        retryRunnable = null
        pingRunnable?.let { main.removeCallbacks(it) }
        pingRunnable = null
        stopMic()
        socket?.close()
        socket = null
        player?.release()
        player = null
    }

    private companion object {
        /** 真机日志抓取 tag：`adb logcat -s ZhiqiuVoice`。 */
        const val LOG_TAG = "ZhiqiuVoice"
        /** 「预热中」同内容去重窗口：重连风暴期不刷屏。 */
        const val WARMING_DEDUPE_MS = 5000L

        /** 日志里不出现 query（token 可能挂在那里）。 */
        fun safeUrl(url: String): String = url.substringBefore('?')
    }
}
