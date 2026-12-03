package com.zhiqiu.voice

import android.app.Notification
import android.app.Notification.Action
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.drawable.Icon
import android.net.ConnectivityManager
import android.net.Network
import android.os.Binder
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.PowerManager
import androidx.core.app.ServiceCompat
import com.zhiqiu.voice.audio.AudioFocusGate
import com.zhiqiu.voice.audio.AudioProbe
import com.zhiqiu.voice.audio.AudioRouteController
import com.zhiqiu.voice.audio.AudioRoutePlan
import com.zhiqiu.voice.audio.CallToneState
import com.zhiqiu.voice.audio.PcmPlayer
import com.zhiqiu.voice.audio.TonePlayer
import com.zhiqiu.voice.data.Prefs
import com.zhiqiu.voice.shared.diagnostics.VoiceLog
import com.zhiqiu.voice.domain.call.MicGate
import com.zhiqiu.voice.domain.call.MicGateResult
import com.zhiqiu.voice.domain.call.micIntentAfterHangup
import com.zhiqiu.voice.domain.call.shouldMicOn
import com.zhiqiu.voice.shared.status.ConnPhase
import com.zhiqiu.voice.shared.status.ConnState
import com.zhiqiu.voice.shared.status.UiCommand
import com.zhiqiu.voice.shared.status.cmd
import com.zhiqiu.voice.shared.status.reduceConn

/**
 * 前台常驻服务：让会话在熄屏 / 切后台后仍然在跑。
 *
 * Android 14 起前台服务必须声明类型（microphone），且类型要跟 manifest 里的
 * `android:foregroundServiceType="microphone"` 对应，否则 startForeground 会抛。
 * 另外该类型**要求 RECORD_AUDIO 已授予**（targetSdk 34），所以 UI 层必须先拿到权限再来起服务。
 *
 * 这里也是「那些跟界面无关的系统资源」的宿主：音频焦点、唤醒锁、等待提示音 ——
 * 它们都得活过 Activity 的生命周期，所以不能放在 Activity 里。
 */
class VoiceService : Service() {

    inner class LocalBinder : Binder() {
        fun service(): VoiceService = this@VoiceService
    }

    /** 引擎实例随服务存活；UI 只是它的一个视图（sink 可插拔）。**外部只经下面的门面访问**。 */
    private lateinit var engine: VoiceEngine

    /** 音频通道执行壳：跟服务同寿命；档位由 [applyPrefs] 灌进来。 */
    private lateinit var route: AudioRouteController

    private var sink: ((VoiceEngine.Ui) -> Unit)? = null

    private val tone = TonePlayer()
    private var focus: AudioFocusGate? = null

    /**
     * 永久丢失焦点（`AUDIOFOCUS_LOSS`）后系统**不会**再主动发 `AUDIOFOCUS_GAIN`，
     * 只靠 onGain 恢复会永远停在「已暂停」（评审 Important 6）。
     * 这里按需有限次重试：占用方（电话/其它 App）一释放就自动续上；
     * 超过上限则保持暂停并提示——手动点麦克风仍可恢复。
     */
    private val mainHandler = Handler(Looper.getMainLooper())
    private var focusRetryAttempts = 0
    private val focusRetry = object : Runnable {
        override fun run() {
            if (!pausedByFocus || !micWanted || !uiAllowsMic) return
            if (focus?.request() == true) {
                val tries = focusRetryAttempts
                focusRetryAttempts = 0
                sink?.invoke(VoiceEngine.Ui.Log(
                    "音频焦点已拿回（重试 $tries 次），通话自动恢复"))
                onFocusGain()
                return
            }
            if (++focusRetryAttempts < FOCUS_RETRY_MAX) {
                mainHandler.postDelayed(this, FOCUS_RETRY_INTERVAL_MS)
            } else {
                sink?.invoke(VoiceEngine.Ui.Log(
                    "音频焦点仍被占用，通话保持暂停（点麦克风可手动恢复）"))
            }
        }
    }
    private var wakeLock: PowerManager.WakeLock? = null

    @Volatile
    private var micWanted = false          // 用户意图：麦克风该开着吗
    @Volatile
    private var pausedByFocus = false      // 本次暂停是「被系统焦点打的」还是「用户自己关的」
    /** 当前麦克风占用方：self / other / none（状态条右侧的占用灯真源）。 */
    @Volatile
    private var busyOwner = "none"
    @Volatile
    private var toneEnabled = true         // 思考期等待提示音开关（高级设置）
    /**
     * 界面是否允许占话筒：只有「对话页 / 设置页 + App 在前台」才为 true
     * （设置页有麦克风面板，允许手动开麦）。
     * 2026-11-01 要求：离开这两页 / 切走别的 App / 熄屏，一律不许再占麦克风。
     */
    @Volatile
    private var uiAllowsMic = false
    /** 通知栏/快照的连接真源：连接相位 + 重连次数（不再拆成三个布尔）。 */
    @Volatile
    private var conn = ConnState()
    @Volatile
    private var lastState = "idle"
    @Volatile
    private var foregroundStarted = false
    /**
     * 「通话真的建立过」的提示音判据（2026-11-04）。
     * **不能用 [micWanted] 代替**：setMic(true) 是先写意图、再申请音频焦点，
     * 焦点申请失败只记日志、**不再挂断**（2026-11-08 D11）；但意图已置 true，
     * 拿它判定会把「从没接通」误认成「接通过」，与「没接通就不补挂断音」相反。
     * 引擎侧挂断时静默清零（见 [CallToneState]）。
     */
    private val callCues = CallToneState()

    /**
     * 网络恢复 → 立刻续链（D12）。退避窗里干等最多 30s，用户体感就是「网回来了还是连不上」。
     * 自动重连到次数上限熄火后同样由它重新拉起（清零次数，见 [VoiceEngine.retryNow]）。
     * 只在「确实断开且用户没关」时生效。
     */
    private val netCallback = object : ConnectivityManager.NetworkCallback() {
        override fun onAvailable(network: Network) {
            // 回调线程不是主线程：retryScheduled/userClosed 都是主线程状态，必须切回来
            // （否则会出现「重复建链」或「撤销用户手动断开」，第三轮评审 Important）。
            mainHandler.post { engine.retryNow() }
        }
    }

    override fun onCreate() {
        super.onCreate()
        route = AudioRouteController(this) { text, err ->
            VoiceLog.log(text, err)
            sink?.invoke(VoiceEngine.Ui.Log(text, err))
        }
        engine = VoiceEngine(
            onUi = { ui ->
                handleUi(ui)          // 服务自己的副作用（焦点/提示音/唤醒锁）
                sink?.invoke(ui)      // 再转给界面（界面可能压根不在前台）
            },
            route = route,
        )
        applyPrefs()
        AudioProbe.attach(this)
        focus = AudioFocusGate(this, onLost = { transient -> onFocusLost(transient) },
            onGain = { onFocusGain() }, onDuck = { ducked -> engine.setDuck(ducked) })
        try {
            getSystemService(ConnectivityManager::class.java)?.registerDefaultNetworkCallback(netCallback)
        } catch (e: Exception) {
            // 少数 ROM 会拒绝注册；重连仍按退避节奏走，只是不享受「网络恢复立即重试」。
            android.util.Log.w("VoiceService", "注册网络回调失败：${e.message}")
        }
        startForegroundCompat()
    }

    fun setUiSink(fn: ((VoiceEngine.Ui) -> Unit)?) {
        sink = fn
    }

    /** 设置变更后由界面调用：立即把新值作用到会话上（不用重启服务）。 */
    fun applyPrefs() {
        // 界面 bind 之后立刻调这个（主线程）。唤醒锁这类系统资源在某些 ROM 上会抛，
        // 不该把 App 带崩 —— 改不动就保持现状，下次设置变更再试。
        try {
            val ctx = this
            toneEnabled = Prefs.tone(ctx)
            if (!toneEnabled) tone.stop()
            engine.playbackBufferMs =
                if (Prefs.lowLatency(ctx)) PcmPlayer.DEFAULT_BUFFER_MS else PcmPlayer.STEADY_BUFFER_MS
            if (Prefs.wakeLock(ctx)) acquireWake() else releaseWake()
            route.update(AudioRoutePlan.from(Prefs.audioChannel(ctx), Prefs.forceAec(ctx)))
        } catch (e: Exception) {
            android.util.Log.w("zhiqiu", "applyPrefs 失败：${e.message}")
        }
    }

    // ------------------------------------------------------------ 麦克风开关
    /**
     * 界面侧（对话页/前后台）授权变化：撤销时立刻闭麦。
     * **不清 micWanted**：那是用户意图；界面回到对话页会重新授权并按意图恢复。
     */
    fun setUiMicAllowed(on: Boolean) {
        uiAllowsMic = on
        if (on) {
            // 回前台（MainActivity.onResume 会调到这里）：断着的话立刻重连，不等退避窗。
            engine.retryNow()
        }
        if (!on) {
            pausedByFocus = false
            cancelFocusRetry()
            engine.setMic(false)
            // 通话还在（切页只是让出麦克风）：焦点留给播放，放掉会让声音变小/中断。
            if (!engine.isCallActive()) maybeAbandonFocus()
            audioRes("none", R.string.busy_none)
        }
        updateNotification()
    }

    fun setMic(on: Boolean) {
        // 界面不在对话页或不在前台：拒绝开麦（否则焦点恢复时会偷偷再开）。
        // 判定走与界面同一个纯函数，别在这里再写一套条件。
        if (on && !shouldMicOn(uiAllowsMic, focusHeld = true, busyOwner, callOn = true).on) return
        micWanted = on
        if (on) {
            pausedByFocus = false
            cancelFocusRetry()
            // 焦点只服务于「播放能 duck / 能被让路」，**不再当开麦的许可证**（D11）：
            // 拿不到也照开 —— 旧实现在这里 hangup()，别的 App 一出声就把整通电话挂掉。
            // 这里**不排焦点重试**：开麦本身不需要焦点，播放侧首次出声（Ui.AiAudio）
            // 会自己申请并在被拒时排重试；在这一支排只会被 focusRetry 的
            // `!pausedByFocus` 前置条件立刻短路（第三轮评审 Minor）。
            val focusOk = focus?.request() != false
            if (!focusOk) {
                sink?.invoke(VoiceEngine.Ui.Log("音频焦点被占用，仍继续通话（对方出声时自动压低/暂停）"))
            }
            acquireWake()
            engine.setMic(true)
            audioRes("self", R.string.busy_self)
            // 只在「从没通话 → 开始通话」这一下响，切页/焦点恢复的重复 setMic 不再响。
            // 焦点没拿到就不响、也**不记「已接通」**：否则用户听不到接通音，挂断时却响一声。
            if (focusOk && callCues.onMicStart()) tone.playCue(TonePlayer.Cue.CONNECT)
        } else {
            // 只是这次不收音（切页/切后台），**不等于挂断**：播放继续，焦点也必须留着
            cancelFocusRetry()
            engine.setMic(false)
            if (!engine.isCallActive()) maybeAbandonFocus()
            audioRes("none", R.string.busy_none)
        }
    }

    /**
     * 挂断：电话语义的「结束通话」——停麦 + 停播 + 通知服务端取消在途轮次。
     * 连接保持，下次点电话键直接接上。
     */
    fun hangup() {
        val wasWanted = micWanted
        micWanted = micIntentAfterHangup()
        pausedByFocus = false
        cancelFocusRetry()
        tone.stop()
        // 真正接通过的通话才响「挂断」音：一次都没接上（打不出去）不补一声。
        // 仍不用 micWanted 判定（见 callCues 注释）。
        val cue = callCues.onHangup()
        if (cue) tone.playCue(TonePlayer.Cue.HANGUP)
        // 现场取证：Service 层这一行排在最前，后面紧跟 Engine 层收尾行
        VoiceLog.log("通话收尾 | 输入: 层=Service 触发=挂断 通话意图=$wasWanted 占用=$busyOwner" +
            " | 结论: 停提示音/挂断音=${if (cue) "响" else "不响"}/停麦停播/放焦点/占用归零" +
            " | 原因: 用户挂断")
        engine.hangup()
        maybeAbandonFocus()
        audioRes("none", R.string.busy_none)
    }

    /** 界面重连/切页回来时读当前值，避免状态灯停留在旧状态。 */
    fun busyOwner(): String = busyOwner

    /**
     * 连接状态唯一真源：主界面/设置卡/通知栏全部读这里，界面不再自持一份再靠事件回灌。
     * 服务已把每条 Ui 事件先落到 [conn] 再转给界面，所以界面在渲染时读到的就是该事件之后的值。
     */
    fun connState(): ConnState = conn

    private fun audioRes(owner: String, textRes: Int) {
        busyOwner = owner
        sink?.invoke(VoiceEngine.Ui.AudioRes(owner, getString(textRes)))
        updateNotification()   // 占用变化也是通知要反映的事实
    }

    fun micOn(): Boolean = micWanted

    /**
     * 进程级状态快照：Activity 重建/重新绑定时用它拉齐，**不重放历史 Ui 事件**。
     * 只暴露只读事实（用户通话意图、音频占用、最近状态机值），不写回引擎。
     * 连接态不在里面：界面永远直读 [connState]，不另存一份。
     */
    fun snapshot(): Snapshot = Snapshot(micWanted, busyOwner, lastState)

    data class Snapshot(
        val mic: Boolean,
        val busyOwner: String,
        val lastState: String,
    )

    /** 出声期手动打断：停本地播放并通知服务端。 */
    fun bargeIn() = engine.bargeIn()

    // ------------------------------------------------------------ 引擎门面
    // 界面只经服务调用引擎，`service?.engine` 这种穿透会让 Engine 变成隐式全局单例（复核 R6）。

    /** 打字输入：直接进 LLM（服务端跳过 ASR）。返回 false = 未连上/握手未完成。 */
    fun sendText(text: String): Boolean = engine.sendText(text)

    /** 建链：会话 id / 历史 / 覆盖项由界面按当前会话组好再传。 */
    fun connect(
        url: String,
        token: String?,
        sessionId: String? = null,
        history: List<Pair<String, String>>? = null,
        overrides: Map<String, Any?>? = null,
    ) = engine.connect(url, token, sessionId, history, overrides)

    /** 断开服务（用户意图）：终止自动重连退避。 */
    fun disconnect() = engine.disconnect()

    // ------------------------------------------------------------ 焦点 / 唤醒
    /**
     * 焦点被抢（2026-11-08 改，D11）——**任何情况都只暂停，永不挂断**：
     * 暂停能自动恢复，挂断要用户重新拨，判不准的事不能选后者。
     *  - `CAN_DUCK` 不走这里（只降音量，见 AudioFocusGate）；
     *  - 临时/永久丢失 → 停麦 + 停播 + 取消在途轮次，焦点回来按需续上。
     */
    private fun onFocusLost(transient: Boolean) {
        micGate(uiAllowsMic, focusHeld = false, callOn = micWanted)
        tone.stop()
        if (micWanted) {
            pausedByFocus = true          // 只有「本来在通话」才值得回来时自动续上
            engine.suspendCall()
        } else {
            engine.bargeIn()              // 没在通话：只是把正在播的回放停掉
        }
        audioRes("other", R.string.busy_other)
        val why = if (transient) "另一个应用临时占用了音频" else "另一个应用接管了音频"
        sink?.invoke(VoiceEngine.Ui.Log("$why，通话已暂停（结束后自动恢复）"))
        // 永久丢失不会再有 GAIN：按需有限次重试拿回（评审 Important 6）。
        if (!transient) scheduleFocusRetry()
    }

    private fun onFocusGain() {
        cancelFocusRetry()
        // 焦点回来不等于就能开麦：界面若已收回授权（离屏/切页/后台），这里必须仍判 off
        if (micGate(uiAllowsMic, focusHeld = true, callOn = pausedByFocus).on) {
            pausedByFocus = false
            engine.setMic(true)
            audioRes("self", R.string.busy_self)
            sink?.invoke(VoiceEngine.Ui.Log("音频焦点已恢复，麦克风重新打开"))
        }
    }

    /**
     * 麦克风闸门（服务侧）：焦点变化/恢复统一用纯函数 [shouldMicOn] 判，
     * 并记一行决策日志（与界面侧同一格式、同一函数，现场按「麦克风闸门」搜）。
     */
    private fun micGate(uiAllows: Boolean, focusHeld: Boolean, callOn: Boolean): MicGate {
        val gate = shouldMicOn(uiAllows, focusHeld, busyOwner, callOn)
        val conclusion = when (gate.result) {
            MicGateResult.ON -> "on"
            MicGateResult.PAUSED -> "暂停"
            MicGateResult.OFF -> "off"
        }
        VoiceLog.log(
            "麦克风闸门 | 输入: uiAllows=$uiAllows focusHeld=$focusHeld busyOwner=$busyOwner callOn=$callOn 来源=焦点" +
                " | 结论: $conclusion | 原因: ${gate.reason.label()}"
        )
        return gate
    }

    private fun cancelFocusRetry() {
        focusRetryAttempts = 0
        mainHandler.removeCallbacks(focusRetry)
    }

    /**
     * 排一次焦点重试。**两种「系统不会再发 GAIN」的情况必须排**：
     * ① 出声时申请被拒（`Ui.AiAudio`）；② 永久丢失（`LOSS`）。
     * 不排就会卡在暂停且永不自动恢复（第二轮评审 Critical）。
     */
    private fun scheduleFocusRetry() {
        focusRetryAttempts = 0
        mainHandler.removeCallbacks(focusRetry)
        mainHandler.postDelayed(focusRetry, FOCUS_RETRY_INTERVAL_MS)
    }

    private fun maybeAbandonFocus() {
        focus?.abandon()
    }

    private fun acquireWake() {
        if (wakeLock != null) return
        if (!Prefs.wakeLock(this)) return
        val pm = getSystemService(Context.POWER_SERVICE) as PowerManager
        wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "zhiqiu:voice").apply {
            acquire(6 * 60 * 60 * 1000L)   // 上限 6 小时，异常忘释放也兜得住
        }
    }

    private fun releaseWake() {
        wakeLock?.let { if (it.isHeld) it.release() }
        wakeLock = null
    }

    // ------------------------------------------------------------ 引擎事件副作用
    private fun handleUi(ui: VoiceEngine.Ui) {
        // 这些是「服务自己的副作用」（提示音 / 音频焦点），**绝不能把进程带崩**。
        // 音频子系统在真机上会按厂商实现抛各种 IllegalStateException ——
        // 一条提示音播不出来，不该等于整个 App 闪退。
        try {
            handleUiInner(ui)
        } catch (e: Exception) {
            android.util.Log.w("zhiqiu", "handleUi 副作用失败：${e.message}")
        }
    }

    private fun handleUiInner(ui: VoiceEngine.Ui) {
        when (ui) {
            is VoiceEngine.Ui.State -> {
                lastState = ui.v
                updateNotification()
                // 思考=等待：给「滴-滴」；一旦出声/回到待机立刻停（提示音绝不能盖住 AI 的话）
                if (ui.v == "thinking") {
                    // **思考期不抢音频焦点**（2026-11-02 改）：提示音走媒体通道，本来
                    // 不需要焦点；在这里 request 会把别人正在放的歌/微信语音按下去，
                    // 表现为「开着本 App，其它 App 语音全不能用」。
                    if (toneEnabled) tone.start()
                } else {
                    tone.stop()
                }
            }
            is VoiceEngine.Ui.Connecting -> {
                conn = conn.connecting(ui.attempt)
                updateNotification()
            }
            is VoiceEngine.Ui.Connected -> {
                conn = conn.connected(ui.ok, ui.reason)
                updateNotification()
                if (!ui.ok) {
                    tone.stop()
                    maybeAbandonFocus()
                    audioRes("none", R.string.busy_none)   // 断链即无占用，别让灯停在「使用中」
                }
            }
            is VoiceEngine.Ui.AiAudio -> {
                if (toneEnabled) tone.stop()
                // 出声前也要夺焦点：拿不到（别人在通话/放音频）就不开口，
                // 通话**暂停**（不是挂断）——焦点回来后自动续上，和主流语音通话一致
                if (focus?.request() == false) {
                    if (micWanted) {
                        pausedByFocus = true
                        engine.suspendCall()
                    } else {
                        engine.bargeIn()
                    }
                    audioRes("other", R.string.busy_other)
                    // 申请被拒后系统不会发 GAIN：必须自己排重试，否则这一轮之后永久暂停。
                    if (micWanted) scheduleFocusRetry()
                }
            }
            is VoiceEngine.Ui.Hangup -> {
                tone.stop()
                // 引擎自己挂断（麦克风启动失败/服务端结束）：**麦克风意图必须同步清零**。
                // 旧实现只在用户 hangup() 里清，引擎自挂断漏清 → 旋转/重建时 applySnapshot
                // 把 micOn 还原成 true → micGate 判 ON → 自动重开麦（真 bug，2026-11-05）。
                micWanted = micIntentAfterHangup()
                pausedByFocus = false
                callCues.onEngineHangup()
                // 占用灯别停在「使用中」
                if (busyOwner == "self") audioRes("none", R.string.busy_none)
            }
            else -> Unit
        }
    }

    // ------------------------------------------------------------ 前台服务
    /**
     * 通知栏必须跟真实状态同步（2026-11-03），且**不许另起一套状态真源**（2026-11-04）：
     * 标题/正文/可用动作全部从 [connStatusKind] 派生，与主界面状态条同一个判断函数。
     * 旧版按 `uiAllowsMic`/`busyOwner` 各自写 `when`，出现「挂断后切后台：通知说已闭麦、
     * 界面说待机」这类自相矛盾。
     */
    private fun notifCmds(): List<UiCommand> =
        reduceConn(conn, micWanted, busyOwner, lastState, micAllowed = uiAllowsMic)

    /**
     * 点通知回到 App：用**包启动器** Intent，不在这里写死界面类名。
     * 服务属系统资源宿主，认识具体 Activity 就是反向依赖（复核 R1）；
     * `singleTop` 的启动页收到通知点击仍是「回到原任务」，与旧写法等价。
     */
    private fun appContentIntent(): Intent =
        packageManager.getLaunchIntentForPackage(packageName)
            ?: Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER).setPackage(packageName)

    private fun buildNotification(): Notification {
        val pi = PendingIntent.getActivity(
            this, 0, appContentIntent(), PendingIntent.FLAG_IMMUTABLE
        )
        val cmds = notifCmds()
        val stateRes = cmds.cmd<UiCommand.NotifState>()?.text ?: R.string.state_idle
        val body = cmds.cmd<UiCommand.NotifBody>()
        val bodyArg = body?.arg
        val bodyText: CharSequence = when {
            body == null -> ""
            bodyArg != null -> getString(body.text, bodyArg)
            else -> getString(body.text)
        }
        val builder = Notification.Builder(this, CHANNEL_ID)
            .setContentTitle(getString(R.string.notify_title, getString(stateRes)))
            .setContentText(bodyText)
            .setSmallIcon(R.drawable.ic_notif)
            .setContentIntent(pi)
        // 通知栏「挂断」= 与 App 内同一个 hangup() 入口（不是暂停）：停麦/停播/取消在途轮次。
        // **只在真的有通话时出现**：在线但没在通话（待机）挂个「挂断」等于撒谎。
        if (conn.online && micWanted) {
            val hangupPi = PendingIntent.getService(
                this, 1,
                Intent(this, VoiceService::class.java).setAction(ACTION_HANGUP),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
            )
            builder.addAction(
                Action.Builder(
                    Icon.createWithResource(this, R.drawable.ic_call_end),
                    getString(R.string.notif_action_hangup),
                    hangupPi
                ).build()
            )
        } else if (conn.phase == ConnPhase.CONNECTING) {
            // 重连退避可能持续很久：通知栏必须给一个「别再试了」的出口
            val stopPi = PendingIntent.getService(
                this, 2,
                Intent(this, VoiceService::class.java).setAction(ACTION_STOP_RETRY),
                PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT
            )
            builder.addAction(
                Action.Builder(
                    Icon.createWithResource(this, R.drawable.ic_stop),
                    getString(R.string.notif_action_stop_retry),
                    stopPi
                ).build()
            )
        }
        return builder.build()
    }

    /** 状态变化时刷新通知；前台还没起来时不刷（startForeground 会带首帧文案）。 */
    private fun updateNotification() {
        if (!foregroundStarted) return
        try {
            val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
            nm.notify(NOTIF_ID, buildNotification())
        } catch (e: Exception) {
            android.util.Log.w("zhiqiu", "通知刷新失败：${e.message}")
        }
    }

    private fun startForegroundCompat() {
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val ch = NotificationChannel(
                CHANNEL_ID,
                getString(R.string.notify_channel_name),
                NotificationManager.IMPORTANCE_LOW
            )
            nm.createNotificationChannel(ch)
        }
        val n = buildNotification()
        // microphone 类型要求 RECORD_AUDIO 已授予：没权限时系统会抛 SecurityException。
        // 与其崩在 onCreate，不如降级为普通前台服务（仍能跑，只是告警级别不同）。
        try {
            ServiceCompat.startForeground(
                this, NOTIF_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE
            )
            foregroundStarted = true
        } catch (e: SecurityException) {
            try {
                // 无录音权限时降级为 dataSync（声明在 manifest，targetSdk 34 必须显式给类型）
                ServiceCompat.startForeground(
                    this, NOTIF_ID, n, ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC
                )
                foregroundStarted = true
            } catch (_: Exception) {
                stopSelf()
            }
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        // 通知栏「挂断」走与 App 内完全一致的路径，绝不另写一套
        if (intent?.action == ACTION_HANGUP) hangup()
        if (intent?.action == ACTION_STOP_RETRY) engine.disconnect()
        return START_STICKY
    }

    override fun onBind(intent: Intent?): IBinder = LocalBinder()

    override fun onDestroy() {
        cancelFocusRetry()
        mainHandler.removeCallbacksAndMessages(null)   // 网络回调排进来的 retryNow 也不再执行
        try {
            getSystemService(ConnectivityManager::class.java)?.unregisterNetworkCallback(netCallback)
        } catch (e: Exception) {
            android.util.Log.w("VoiceService", "注销网络回调失败：${e.message}")
        }
        tone.release()
        maybeAbandonFocus()
        releaseWake()
        // onCreate 若在 engine 赋值前就失败过，这里再碰它会
        // UninitializedPropertyAccessException —— 服务销毁路径不能自己再崩一次。
        if (::engine.isInitialized) engine.release()
        super.onDestroy()
    }

    companion object {
        const val CHANNEL_ID = "zhiqiu_voice"
        const val NOTIF_ID = 4271
        /** 通知栏「挂断」动作：直接进 [hangup]，与界面按钮同一条路径。 */
        const val ACTION_HANGUP = "com.zhiqiu.voice.action.HANGUP"
        /** 通知栏「停止重连」：等价于界面上的断开（引擎 userClosed 会终止退避）。 */
        const val ACTION_STOP_RETRY = "com.zhiqiu.voice.action.STOP_RETRY"
        /** 永久丢失焦点后的重试节奏：3s 一次、最多 20 次（≈1 分钟），之后交给手动恢复。 */
        const val FOCUS_RETRY_INTERVAL_MS = 3000L
        const val FOCUS_RETRY_MAX = 20
    }
}
