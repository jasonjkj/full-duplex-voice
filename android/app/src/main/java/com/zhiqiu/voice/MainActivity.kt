package com.zhiqiu.voice

import android.Manifest
import android.animation.ValueAnimator
import android.content.ActivityNotFoundException
import android.content.BroadcastReceiver
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.ServiceConnection
import android.content.res.ColorStateList
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.IBinder
import android.os.PowerManager
import android.text.SpannableString
import android.text.Spanned
import android.text.style.ForegroundColorSpan
import android.text.style.RelativeSizeSpan
import android.view.View
import android.view.WindowManager
import android.view.animation.LinearInterpolator
import android.widget.ImageView
import android.widget.Toast
import androidx.activity.result.contract.ActivityResultContracts
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.app.AppCompatActivity
import androidx.core.content.ContextCompat
import androidx.core.view.ViewCompat
import com.google.android.material.color.MaterialColors
import com.zhiqiu.voice.data.Conversation
import com.zhiqiu.voice.data.ConversationStore
import com.zhiqiu.voice.data.Msg
import com.zhiqiu.voice.data.Prefs
import com.zhiqiu.voice.data.ROLE_ASSISTANT
import com.zhiqiu.voice.data.ROLE_USER
import com.zhiqiu.voice.data.TYPE_IMAGE
import com.zhiqiu.voice.data.TYPE_TEXT
import com.zhiqiu.voice.data.TYPE_VIDEO
import com.zhiqiu.voice.shared.diagnostics.BootTrace
import com.zhiqiu.voice.shared.diagnostics.CrashLog
import com.zhiqiu.voice.shared.diagnostics.LaunchGate
import com.zhiqiu.voice.shared.diagnostics.ThinkingStatus
import com.zhiqiu.voice.shared.diagnostics.TurnMeter
import com.zhiqiu.voice.shared.diagnostics.VoiceLog
import com.zhiqiu.voice.media.MediaSink
import com.zhiqiu.voice.net.CheckResult
import com.zhiqiu.voice.net.UpdateChecker
import com.zhiqiu.voice.net.UpdateInfo
import com.zhiqiu.voice.net.downloadPercent
import com.zhiqiu.voice.net.sizeMbText
import com.zhiqiu.voice.databinding.ActivityMainBinding
import com.zhiqiu.voice.databinding.PageChatBinding
import com.zhiqiu.voice.databinding.PageLogsBinding
import com.zhiqiu.voice.databinding.PageSessionsBinding
import com.zhiqiu.voice.databinding.PageSettingsBinding
import com.zhiqiu.voice.common.listener.BinderRegistry
import com.zhiqiu.voice.common.streaming.StreamDisposition
import com.zhiqiu.voice.common.streaming.streamDisposition
import com.zhiqiu.voice.domain.call.MicGate
import com.zhiqiu.voice.domain.call.MicTap
import com.zhiqiu.voice.domain.call.bargeVisible
import com.zhiqiu.voice.domain.call.canRestoreMic
import com.zhiqiu.voice.domain.call.keepsMicInBackground
import com.zhiqiu.voice.domain.call.keepsMicOnScreenOff
import com.zhiqiu.voice.domain.call.keepsScreenOn
import com.zhiqiu.voice.domain.call.micTap
import com.zhiqiu.voice.domain.call.rippleActive
import com.zhiqiu.voice.domain.call.shouldMicOn
import com.zhiqiu.voice.domain.chat.SendDecision
import com.zhiqiu.voice.domain.chat.SendRejectReason
import com.zhiqiu.voice.domain.chat.sendGuard
import com.zhiqiu.voice.shared.status.A11yCue
import com.zhiqiu.voice.shared.status.CallKeyTarget
import com.zhiqiu.voice.shared.status.ConnPhase
import com.zhiqiu.voice.shared.status.ConnState
import com.zhiqiu.voice.shared.status.MicTone
import com.zhiqiu.voice.shared.status.Page
import com.zhiqiu.voice.shared.status.StageBarState
import com.zhiqiu.voice.shared.status.StatusLine
import com.zhiqiu.voice.shared.status.TurnLabelKind
import com.zhiqiu.voice.shared.status.TurnStage
import com.zhiqiu.voice.shared.status.UiCommand
import com.zhiqiu.voice.shared.status.applyCallKey
import com.zhiqiu.voice.shared.status.brainShortRes
import com.zhiqiu.voice.shared.status.callKeyVisual
import com.zhiqiu.voice.shared.status.cmd
import com.zhiqiu.voice.shared.status.diagTimingText
import com.zhiqiu.voice.shared.status.pagePlan
import com.zhiqiu.voice.shared.status.reduceCall
import com.zhiqiu.voice.shared.status.reduceConn
import com.zhiqiu.voice.shared.status.statusLine
import com.zhiqiu.voice.shared.status.stageBar
import com.zhiqiu.voice.shared.status.stageLabelRes
import com.zhiqiu.voice.shared.status.stageOf
import com.zhiqiu.voice.shared.status.turnLabelKind
import com.zhiqiu.voice.shared.status.turnStateRes
import com.zhiqiu.voice.domain.chat.ChatAction
import com.zhiqiu.voice.domain.chat.ChatEvent
import com.zhiqiu.voice.domain.chat.ChatSnapshot
import com.zhiqiu.voice.domain.chat.ChatStep
import com.zhiqiu.voice.domain.chat.reduceChat
import com.zhiqiu.voice.domain.overrides.ActiveOverrides
import com.zhiqiu.voice.domain.overrides.OverrideMenu
import com.zhiqiu.voice.domain.overrides.SlotFailure
import com.zhiqiu.voice.domain.overrides.bargeIsKeyword
import com.zhiqiu.voice.domain.overrides.correctedOverride
import com.zhiqiu.voice.domain.overrides.slotStatusText
import com.zhiqiu.voice.domain.overrides.statusValues
import com.zhiqiu.voice.domain.session.RestoreSnapshot
import com.zhiqiu.voice.domain.session.TurnOwnership
import com.zhiqiu.voice.domain.session.reduceRestore
import com.zhiqiu.voice.feature.logs.LogsBinder
import com.zhiqiu.voice.feature.logs.LogsConnectionFacts
import com.zhiqiu.voice.feature.logs.LogsHost
import com.zhiqiu.voice.feature.settings.SettingsBinder
import com.zhiqiu.voice.feature.settings.SettingsConnSnapshot
import com.zhiqiu.voice.feature.settings.SettingsHost
import com.zhiqiu.voice.shared.platform.OpenFileResult
import com.zhiqiu.voice.shared.platform.copyText
import com.zhiqiu.voice.shared.platform.openFile
import com.zhiqiu.voice.shared.platform.shareText
import com.zhiqiu.voice.feature.chat.ChatBinder
import com.zhiqiu.voice.feature.chat.ChatHost
import com.zhiqiu.voice.shared.status.RenderKind
import com.zhiqiu.voice.shared.status.RenderSurface
import com.zhiqiu.voice.feature.sessions.SessionsBinder
import com.zhiqiu.voice.feature.sessions.SessionsHost
import com.zhiqiu.voice.shared.status.renderSurfaces
import java.io.File
import kotlin.concurrent.thread

/**
 * 四页签壳：对话（聊天流 + 输入栏）/ 会话 / 日志 / 设置。
 *
 * 它只是 [VoiceEngine] 的一个视图：真正的会话活在前台服务里，
 * 熄屏/切后台不中断，回来再绑一次就能接着看（sink 可插拔）。
 *
 * 权限时序（v1.1 修的坑）：`microphone` 类型前台服务要求 RECORD_AUDIO **已授予**，
 * 所以必须先请求权限、回调里再 startForegroundService —— 反过来首次安装必崩（SecurityException）。
 */
class MainActivity : AppCompatActivity() {

    private lateinit var binding: ActivityMainBinding
    private lateinit var chat: PageChatBinding
    private lateinit var sessions: PageSessionsBinding
    private lateinit var logs: PageLogsBinding
    private lateinit var settings: PageSettingsBinding

    private lateinit var store: ConversationStore
    /** 媒体落盘：只持目录（不持 Context），见 MediaSink。 */
    private val mediaSink by lazy { MediaSink(File(filesDir, "inbound-media")) }
    private lateinit var chatBinder: ChatBinder
    private lateinit var sessionsBinder: SessionsBinder
    private lateinit var logsBinder: LogsBinder
    private lateinit var settingsBinder: SettingsBinder
    /** 页面 Binder 登记表：装配即入册，销毁时一次摘完（收口⑤「注册了忘解绑」的结构保证）。 */
    private val binders = BinderRegistry()

    private var service: VoiceService? = null
    private var bound = false
    /** 绑定重建中：Ui 事件先进缓冲，等快照应用完再回放。 */
    private var restoring = false
    private val restoreBuffer = mutableListOf<VoiceEngine.Ui>()
    private val restoreLock = Any()
    /**
     * 连接状态**唯一真源在服务**（[VoiceService.connState]）；界面只是它的投影，
     * 不再自持一份再靠事件回灌（那正是「界面绿灯、服务说断开」的来路）。
     * 绑定前与服务进程没了 → 落回离线。
     */
    private val connState: ConnState get() = service?.connState() ?: ConnState()
    private val connected: Boolean get() = connState.online
    private var lastState = "idle"       // 最近一轮服务端状态机值（状态条文字要用）
    /** 当前段起点（elapsedRealtime）；0 = 还没进任何段。 */
    private var stageSince = 0L
    private var stageNow: TurnStage? = null
    /** 本次连接是为哪条会话建的：采纳服务端会话键时只写它，迟到帧不许串到新会话。 */
    private var connConvId: String? = null
    /** 进入 thinking 的本地时刻；离开即清。只用于状态条秒数，不参与链路。 */
    private var thinkingSince = 0L
    /** ready 里的实际大脑（用户没选手动档时用它）。 */
    private var serverLlm: String? = null
    /** ready 下发的打断方式；用户没选时用它判断要不要提示「说打断」。 */
    private var serverBarge: String? = null
    /** 麦克风占用方（状态条第二行的麦克风面板）：self / other / none。 */
    private var busyOwner = "none"
    private var micOn = false
    /**
     * 屏幕是否已熄（用户按电源键锁屏）。熄屏与「切走别的 App」是两条不同的让麦语义：
     * 熄屏默认继续收音（对齐豆包/元宝），切走仍按「后台继续通话」开关走。
     */
    private var screenOff = false
    /** 用户主动离开（Home / 最近任务）：用来把「熄屏」和「切走」彻底分开。 */
    private var userLeft = false
    /** 上一次的常亮结论：只在翻转时打一行日志，避免逐帧刷屏。 */
    private var keepScreenOnNow = false

    /**
     * 熄屏/亮屏：`ACTION_SCREEN_OFF` 可能晚于 `onPause`，所以这里要主动把麦克风补回来，
     * 否则「熄屏继续通话」会被 onPause 的让麦抢先执行成失聪。
     */
    private val screenReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            when (intent?.action) {
                Intent.ACTION_SCREEN_OFF -> {
                    screenOff = true
                    // 只补「熄屏导致的中断」：用户自己按 Home 离开后屏幕再自动锁，
                    // 不能把麦克风偷偷打开（否则后台一直占麦）。
                    if (!userLeft && keepMicOnScreenOff() && micGate("熄屏恢复麦", canMic = true).on) {
                        service?.setUiMicAllowed(true)
                        service?.setMic(true)
                        VoiceLog.log("熄屏保留麦 · screenOff=true · keep=true")
                    } else if (micOn) {
                        VoiceLog.log("熄屏保留麦 · screenOff=true · keep=false · userLeft=$userLeft")
                    }
                }
                Intent.ACTION_SCREEN_ON -> {
                    screenOff = false
                    syncMicIcon()
                }
            }
        }
    }
    /** 上一次读屏播报用过的那一句；用来去重，防止连续事件刷屏。 */
    private var a11yLastCue = A11yCue.NONE
    /**
     * 轮次归属唯一所有者：本轮发言/回答属于哪条会话、在途回答累计文本。
     * 见 `domain/session/TurnOwnership`（切会话不串字、不丢尾帧的语义都在那里）。
     */
    private val turn = TurnOwnership()
    private var lastToastMsg: String? = null
    private var lastToastAt = 0L
    /** 档位装配失败弹窗：同一次连接里每个槽位只弹一次（判定在 domain/overrides）。 */
    private val slotFailOnce = SlotFailure.Once()
    private var started = false        // 前台服务只起一次
    private var curPage = PAGE_CHAT    // 当前页：只有对话页/设置页才允许开麦

    /** 服务端下发的槽位菜单（真源在服务端）；从没连上过时只有本地缓存的兜底项。 */
    private var ovMenu: OverrideMenu = OverrideMenu()

    /** 本连接实际生效的覆盖（服务端已过滤）；对话页状态行据此判断是否偏离默认。 */
    private var activeOv: ActiveOverrides = ActiveOverrides()

    /** 「听」实际生效的 provider（ready 里带回；断链即清）。 */
    private var asrProvider: String? = null

    private val meter = TurnMeter()

    /** 「思考中」扫光动画：只在 thinking 时跑，别的状态取消，别让动画白跑耗电。 */
    private var thinkingAnim: ValueAnimator? = null

    /** 扫光条的「等一下再出现」任务：避免 300ms 内就回复完的请求闪一下线。 */
    private var thinkingPending = false
    private val showThinkingBar = Runnable { showThinkingBarNow() }

    private val conn = object : ServiceConnection {
        override fun onServiceConnected(name: ComponentName?, s: IBinder?) {
            val binder = s as? VoiceService.LocalBinder ?: return   // 跨进程/异常绑定不该崩
            val svc = binder.service()
            service = svc
            bound = true
            // 重建期：先缓冲 Ui 事件，读完快照后再按序回放，避免「快照旧值覆盖新事件」或丢包
            restoring = true
            svc.setUiSink { ui -> deliver(ui) }
            svc.applyPrefs()
            applySnapshot(svc.snapshot())
            val pending = synchronized(restoreLock) {
                restoring = false
                restoreBuffer.toList().also { restoreBuffer.clear() }
            }
            pending.forEach { render(it) }
            val canMic = pageAllowsMic(curPage) &&
                lifecycle.currentState.isAtLeast(androidx.lifecycle.Lifecycle.State.RESUMED)
            svc.setUiMicAllowed(canMic)
            // 快照恢复了 micOn 后，onResume 可能已先跑过：这里补一次「按用户意图恢复通话」
            if (micGate("绑定完成", canMic).on) svc.setMic(true)
            busyOwner = svc.busyOwner()
            syncBusyStrip()
            syncUi()
            // 自动连接放到绑定完成之后：重建时先读快照，避免对着一个已连上的服务再 connect 一次
            if (Prefs.autoConnect(this@MainActivity) && !connected && connState.phase != ConnPhase.CONNECTING) {
                connectNow("自动连接")
            }
        }

        override fun onServiceDisconnected(name: ComponentName?) {
            service = null
            bound = false
            // 服务进程没了：界面必须回到离线，不能停在旧的绿灯（connState 读不到服务即离线）
            micOn = false
            syncChatTitle()
            syncMicIcon()
            syncStatusStrip()
            refreshConnCard()
            syncUi()
        }
    }

    // ------------------------------------------------------------ 生命周期
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        BootTrace.mark(this, "create")
        // **第一句就查崩溃留痕**：只有**真实堆栈**才去现场页，
        // 剩下的 onCreate 一律不执行。这样哪怕崩溃点就在下面这行 inflate，
        // 下一次启动也一定拿得到线索（否则一打开就崩 = 永远走不到设置页，
        // 写在文件里的栈等于白写）。
        // 仅剩启动脚印（启动途中被系统杀掉等）不算崩溃：清掉后正常启动，绝不拦用户。
        when (CrashLog.launchGate(CrashLog.has(this), BootTrace.readPrev(this))) {
            LaunchGate.CRASH_PAGE -> {
                // 注意：**这里不能 BootTrace.done()**。上轮脚印已经由 App.onCreate
                // 的第一次 mark 滚存成 boot_prev.txt，done() 只删本轮；但若提前把
                // prev 清了，崩溃页的「最后一步」就是空白 —— 这个坑踩过。
                // 由 CrashActivity 自己 takeStuck() 取走。
                startActivity(Intent(this, CrashActivity::class.java))
                finish()
                return
            }
            LaunchGate.CLEAR_FOOTPRINT -> BootTrace.clear(this)
            LaunchGate.NORMAL -> Unit
        }
        binding = ActivityMainBinding.inflate(layoutInflater)
        BootTrace.mark(this, "inflate")
        setContentView(binding.root)
        chat = PageChatBinding.bind(binding.pageChat.root)
        sessions = PageSessionsBinding.bind(binding.pageSessions.root)
        logs = PageLogsBinding.bind(binding.pageLogs.root)
        settings = PageSettingsBinding.bind(binding.pageSettings.root)
        BootTrace.mark(this, "bind")

        store = ConversationStore(File(filesDir, "sessions.json"), MAX_SESSIONS).apply { load() }
        BootTrace.mark(this, "store")

        // 亮屏/熄屏广播：只服务「熄屏继续通话」与常亮重算，注册后一直活到 onDestroy。
        ContextCompat.registerReceiver(
            this, screenReceiver,
            IntentFilter().apply {
                addAction(Intent.ACTION_SCREEN_OFF)
                addAction(Intent.ACTION_SCREEN_ON)
            },
            ContextCompat.RECEIVER_NOT_EXPORTED,
        )

        setupChatPage()
        BootTrace.mark(this, "chat")
        setupSessionPage()
        BootTrace.mark(this, "sessions")
        setupLogsPage()
        BootTrace.mark(this, "logs")
        setupSettingsPage()
        BootTrace.mark(this, "settings")
        setupNav()
        BootTrace.mark(this, "nav")
        syncStatusStrip()          // 初始就是红灯「未连接」，别等第一次事件才有反馈
        syncBusyStrip()            // 麦克风面板同理：先摆好灰色「关闭」，别留个白点

        loadActiveConversation()
        BootTrace.mark(this, "load")
        requestPermsThenStart()
        BootTrace.mark(this, "perms")
        BootTrace.done(this)          // 走到这儿 = 这次启动成功
    }

    /**
     * 退到后台 / 熄屏 / 切走别的 App：
     * - **熄屏**（按电源键）：按「熄屏继续通话」开关决定是否保留麦克风（默认保留）；
     * - **切走别的 App**：按「后台继续通话」开关决定（默认让出）。
     */
    override fun onPause() {
        VoiceLog.onChange = null
        // 界面已不可见：涟漪不必再跑 30fps（保留麦克风时它也不该在后台空转）
        if (::chatBinder.isInitialized) chatBinder.renderRipple(false)
        // 用「电源状态 + 是否用户主动离开」重算，而不是只置 true：
        // 广播漏收时残留的 true 会把「切走 App」误判成「熄屏」，导致后台偷偷占麦。
        screenOff = !userLeft && !isInteractive()
        if (!keepMicInBackground()) pauseMic()
        super.onPause()
        // super 之后 lifecycle 才落到 STARTED：这时重算才真的会把常亮清掉
        syncKeepScreenOn()
    }

    /**
     * 用户按 Home / 最近任务离开：与「熄屏」彻底分开（熄屏不会触发这个回调）。
     * 标志在 [onResume] 复位。
     */
    override fun onUserLeaveHint() {
        userLeft = true
        screenOff = false
        super.onUserLeaveHint()
    }

    private fun isInteractive(): Boolean =
        (getSystemService(Context.POWER_SERVICE) as? PowerManager)?.isInteractive ?: true

    private fun keepMicInBackground(): Boolean {
        if (!pageAllowsMic(curPage)) return false
        return if (screenOff) {
            keepsMicOnScreenOff(micOn, Prefs.screenOffCall(this), pageAllowsMic = true)
        } else {
            keepsMicInBackground(micOn, Prefs.backgroundCall(this), pageAllowsMic = true)
        }
    }

    /** 熄屏那一下的单独判据：广播里用，和 [keepMicInBackground] 同一口径。 */
    private fun keepMicOnScreenOff(): Boolean =
        keepsMicOnScreenOff(micOn, Prefs.screenOffCall(this), pageAllowsMic(curPage))

    /**
     * 离开对话页/设置页或离屏：撤销麦克风授权（服务立刻停麦，焦点恢复也不许偷偷再开）。
     * 注意**不清 micOn**：那是用户「要不要通话」的意图，回到对话页时按它恢复。
     */
    private fun pauseMic() {
        micGate("离屏/切页", canMic = false)
        service?.setUiMicAllowed(false)
        // 离屏/切页时把顶部涟漪停掉：不留一个在后台空转 30fps 的帧循环
        if (::chatBinder.isInitialized) chatBinder.renderRipple(false)
    }

    override fun onResume() {
        super.onResume()
        screenOff = false
        userLeft = false
        // 日志页实时刷新：引擎在服务里照写，界面只是订阅一下
        VoiceLog.onChange = { runOnUiThread { onVoiceLogChanged() } }
        if (pageAllowsMic(curPage)) {
            service?.setUiMicAllowed(true)
            if (micGate("回到前台", canMic = true).on) service?.setMic(true)   // 恢复用户原本要的通话状态
            syncRipple()   // 后台保留麦期间可能一直在说话，回来要把涟漪接上
        }
        // 回前台重算「暂停/通话」外观：焦点或页面切换可能已让麦克风让出
        syncMicIcon()
        syncStatusStrip()
        syncKeepScreenOn()
    }

    /**
     * 麦克风闸门（界面侧）：页面/前台 + 用户通话意图交给纯函数 [shouldMicOn]，
     * 结论只用于「要不要恢复通话」；同时记一行决策日志（不逐帧、只按事件）。
     */
    private fun micGate(source: String, canMic: Boolean): MicGate {
        val gate = shouldMicOn(canMic, focusHeld = true, busyOwner, callOn = micOn)
        VoiceLog.log(
            "麦克风闸门 | 输入: uiAllows=$canMic focusHeld=true busyOwner=$busyOwner callOn=$micOn 来源=$source" +
                " | 结论: ${if (gate.on) "on" else "off"} | 原因: ${gate.reason.label()}"
        )
        return gate
    }

    override fun onDestroy() {
        if (::binding.isInitialized) binding.flThinking.removeCallbacks(showThinkingBar)
        thinkingAnim?.cancel()
        thinkingAnim = null
        if (bound) {
            service?.setUiSink(null)
            try {
                unbindService(conn)
            } catch (_: Exception) {
            }
            bound = false
        }
        // 页面监听器统一在登记表里一次解绑（唯一调用点在 onDestroy）。
        // 放在 super.onDestroy() **之前**：
        // super 走完生命周期即 DESTROYED，任何残留 View 回调都不应在 teardown 期间执行业务。
        try {
            unregisterReceiver(screenReceiver)
        } catch (_: Exception) {
            // 未注册成功（极少数 ROM）时忽略
        }
        binders.detachAll()
        super.onDestroy()
    }

    // ------------------------------------------------------------ 权限 → 前台服务
    private fun hasRecord(): Boolean =
        ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) ==
            android.content.pm.PackageManager.PERMISSION_GRANTED

    private fun requestPermsThenStart() {
        val need = mutableListOf<String>()
        if (!hasRecord()) need.add(Manifest.permission.RECORD_AUDIO)
        if (Build.VERSION.SDK_INT >= 33 &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) !=
            android.content.pm.PackageManager.PERMISSION_GRANTED
        ) need.add(Manifest.permission.POST_NOTIFICATIONS)
        // API 31+：没有它 setCommunicationDevice / 枚举 BT 通信设备会 SecurityException
        if (Build.VERSION.SDK_INT >= 31 &&
            ContextCompat.checkSelfPermission(this, Manifest.permission.BLUETOOTH_CONNECT) !=
            android.content.pm.PackageManager.PERMISSION_GRANTED
        ) need.add(Manifest.permission.BLUETOOTH_CONNECT)

        if (need.isEmpty()) {
            startAndBind()
        } else {
            registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { _ ->
                // 录音被拒也起服务：文字/图片路径不依赖麦克风，语音键单独引导授权
                // 蓝牙被拒不阻断：回落手机麦/喇叭，[通道] 日志会记
                startAndBind()
            }.launch(need.toTypedArray())
        }
    }

    private fun startAndBind() {
        if (!started) {
            ContextCompat.startForegroundService(this, Intent(this, VoiceService::class.java))
            started = true
        }
        if (!bound) bindService(Intent(this, VoiceService::class.java), conn, Context.BIND_AUTO_CREATE)
    }

    /** 通话前检查录音权限；被拒时引导去系统设置，而不是让服务静默不启动。 */
    private fun requireRecordPermission(): Boolean {
        if (hasRecord()) return true
        AlertDialog.Builder(this)
            .setTitle(R.string.mic_perm_title)
            .setMessage(R.string.mic_perm_body)
            .setPositiveButton(R.string.mic_perm_open) { _, _ ->
                startActivity(
                    Intent(
                        android.provider.Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                        Uri.parse("package:$packageName")
                    )
                )
            }
            .setNegativeButton(R.string.action_cancel, null)
            .show()
        return false
    }

    /** 重建期缓冲 Ui 事件，避免快照与实时事件的竞态丢包。 */
    private fun deliver(ui: VoiceEngine.Ui) {
        synchronized(restoreLock) {
            if (restoring) {
                restoreBuffer.add(ui)
                return
            }
        }
        render(ui)
    }

    /** 用服务快照拉齐界面（只做映射，不改服务状态）。连接态由 [connState] 直读，不在此写回。 */
    private fun applySnapshot(s: VoiceService.Snapshot) {
        micOn = s.mic
        busyOwner = s.busyOwner
        lastState = s.lastState
        syncChatTitle()
        syncMicIcon()
        syncStatusStrip()
        syncBusyStrip()
        refreshConnCard()
    }

    // ------------------------------------------------------------ 页签
    private fun setupNav() {
        // 右上角「新建对话」（图标+文字，只有对话页可见）
        binding.toolbar.setOnMenuItemClickListener { item ->
            when (item.itemId) {
                R.id.action_new_chat -> { newChat(); true }
                else -> false
            }
        }
        // 通话入口在标题栏 ⊕ 左边：actionLayout 不是菜单项常规点击，监听要挂在视图本身
        bindCallKey()
        binding.navBar.setOnItemSelectedListener { item ->
            showPage(
                when (item.itemId) {
                    R.id.nav_sessions -> PAGE_SESSIONS
                    R.id.nav_logs -> PAGE_LOGS
                    R.id.nav_settings -> PAGE_SETTINGS
                    else -> PAGE_CHAT
                }
            )
            true
        }
    }

    /** 哪些页允许占话筒：对话页（正常通话）+ 设置页（麦克风面板里手动开麦）。 */
    private fun pageAllowsMic(p: Int) = pagePlan(p).allowsMic

    /**
     * 界面此刻是否允许真占话筒（页面 + 前台）：给状态归约与通话键外观用，
     * 与开麦判定 [shouldMicOn] 的 `uiAllows` 同一口径，避免两处各写一套。
     */
    private fun micAllowedNow(): Boolean =
        pageAllowsMic(curPage) &&
            lifecycle.currentState.isAtLeast(androidx.lifecycle.Lifecycle.State.RESUMED)

    private fun showPage(p: Int) {
        curPage = p
        val plan = pagePlan(p)
        binding.pageChat.root.visibility = if (p == PAGE_CHAT) View.VISIBLE else View.GONE
        binding.pageSessions.root.visibility = if (p == PAGE_SESSIONS) View.VISIBLE else View.GONE
        binding.pageLogs.root.visibility = if (p == PAGE_LOGS) View.VISIBLE else View.GONE
        binding.pageSettings.root.visibility = if (p == PAGE_SETTINGS) View.VISIBLE else View.GONE
        // 「怎么打断」那行按切页时刻的生效值重算（离线/改过覆盖后进设置页也不会停在旧文案）
        if (p == PAGE_SETTINGS && ::settingsBinder.isInitialized) settingsBinder.renderBargeHint()
        // 只有「对话页 / 设置页 + 前台」才允许占麦克风：切到会话/日志就闭麦
        if (plan.allowsMic) {
            service?.setUiMicAllowed(true)
            if (micGate("切回对话页", canMic = true).on) service?.setMic(true)
            syncRipple()                       // 回来时若正处在「说话中」，涟漪要能接上
        } else pauseMic()
        syncKeepScreenOn()
        // 外壳状态条只留给对话页。设置页自有「服务器/麦克风」面板；
        // 会话页、日志页不通话，这一行是多余的（2026-11-02）。
        // 例外：通话暂停（让出麦克风）时，任何页都保留这一行说明「为什么没在收音」，
        // 否则用户只看到通话键还在，以为状态坏了（2026-11-30 方案 A）。
        stripAllowed = plan.statusStripVisible
        syncStatusStrip()
        // 工具栏右上角「新建对话」：只在对话页显示（会话页已有文字按钮，别重复）
        binding.toolbar.menu.findItem(R.id.action_new_chat)?.isVisible = plan.newChatVisible
        // 通话键的显隐与外观统一由 renderCallKey 决定（暂停时在非对话页也要常驻可挂断）
        renderCallKey()
        if (plan.titleRes != 0) binding.toolbar.title = getString(plan.titleRes) else syncChatTitle()
        if (plan.refreshSessions) refreshSessionList()
        if (plan.refreshLogs) refreshLogs()
        if (plan.syncChatChrome) {
            syncStatusStrip()
            syncSpeakControls()
            syncBusyStrip()
        }
    }

    // ------------------------------------------------------------ 对话页
    /** 对话页宿主：控件动作转回本 Activity 的业务入口（Binder 只管画与接线）。 */
    private val chatHost = object : ChatHost {
        // 空会话欢迎语：称呼可配（设置→高级→称呼），默认「朋友」（真名不进库）
        override fun helloText() = getString(R.string.chat_hello, Prefs.nickname(this@MainActivity))
        override fun onSendClicked() = sendTyped()
        override fun onMicClicked() {
            if (!requireRecordPermission()) return
            when (micTap(connected, micOn)) {
                MicTap.OFFLINE -> toast(getString(R.string.toast_call_offline))
                MicTap.CALL -> setCalling(true)
                MicTap.HANGUP -> setCalling(false)
            }
        }
        override fun onBargeClicked() {
            // 思考期也要能取消在途回答（2026-11-12 主人实测要求）；空闲/聆听期没有可取消的轮
            if (!connected || lastState !in setOf("speaking", "thinking")) return
            service?.bargeIn()
        }
        override fun onMicHoldClicked() = restoreMic()
        override fun onOpenMedia(path: String, mime: String) = openInbound(path, mime)
    }

    private fun setupChatPage() {
        // 工厂注册：构造与入册一步完成，「构造了却没入册」写不出来
        chatBinder = binders.bind { ChatBinder(chat, chatHost) }
        chatBinder.setup()
        binding.llBusy.setOnClickListener { if (busyOwner == "other") restoreMic() }
        syncMicIcon()
        renderSlotStatus()
        syncSpeakControls()
    }

    /**
     * 接通 / 挂断的唯一入口：界面状态与服务动作永远同步（别两处各写一半）。
     * 挂断走**电话语义**：立刻停播、藏掉打断、状态条回到待机，连接本身保持。
     */
    private fun setCalling(on: Boolean) {
        if (micOn == on) return
        micOn = on
        if (on) {
            // 话筒从这一刻起归当前会话：之后切走再定稿的字幕仍写回它
            turn.pendingConvId = store.active().id
            service?.setMic(true)
        } else service?.hangup()
        if (!on) endCallUi()
        syncMicIcon()
        syncStatusStrip()
        syncSpeakControls()
    }

    /** 挂断后的界面收尾：服务端后续的 state 事件不许再把「聆听中/说话中/打断」摆出来。 */
    private fun endCallUi() {
        // 收尾：这一轮还画在当前会话上就先把尾帧吐完再定稿（不丢字）；
        // 已经切到别的会话就整帧丢弃，绝不把上一轮的字吐进新会话。
        val tail = streamDisposition(turn.streamConvId, store.active().id)
        // 现场取证：Activity 层收尾单独一行（与 Service/Engine 那两行同一时刻，便于核对顺序）
        VoiceLog.log("通话收尾 | 输入: 层=Activity 状态=$lastState 本轮归属=${turn.streamConvId ?: "无"}" +
            " 尾帧=${if (tail == StreamDisposition.FLUSH) "吐完" else "丢弃"}" +
            " | 结论: 回待机/收思考条/藏三点/定稿流/播挂断/清本轮归属 | 原因: 用户挂断")
        lastState = "idle"
        armThinkingClock(false)
        setThinkingBar(false)
        chatBinder.hideTyping()
        chatBinder.finishStream(tail)
        chatBinder.finalizeStream(null)
        chatBinder.renderRipple(false)
        // 挂断本身是「粗粒度事件」，这里单独播一句（不能靠状态条映射，
        // 否则「离线→在线待机」也会被误播成已挂断）
        announceText(R.string.a11y_hangup)
        // 通话结束 = 本轮归属作废：别再让迟到的 transcript/delta 写进任何会话
        turn.clearPendingAndStream()
    }

    /** 被其它 App 占麦后手动恢复：不自动抢回，只响应用户这一下（暂停中的通话直接续上）。 */
    private fun restoreMic() {
        if (!canRestoreMic(connected, busyOwner)) return
        if (micOn) service?.setMic(true) else setCalling(true)
    }

    private fun sendTyped() {
        val t = chatBinder.inputText()
        val svc = service
        when (val d = sendGuard(t, connected = connected, hasEngine = svc != null)) {
            SendDecision.Ignore -> return
            is SendDecision.Reject -> toast(
                getString(
                    when (d.reason) {
                        SendRejectReason.NEED_CONNECTION -> R.string.toast_need_host
                    }
                )
            )
            is SendDecision.Send -> if (svc?.sendText(d.text) == true) {
                val conv = store.active()
                store.append(conv.id, ROLE_USER, d.text)
                turn.turnConvId = conv.id
                turn.pendingConvId = conv.id
                chatBinder.addUserBubble(d.text)
                chatBinder.clearInput()
                turn.pendingLocalConvId = conv.id
                scrollChat(force = true)
            }
        }
    }

    private fun scrollChat(force: Boolean = false) = chatBinder.scroll(force)

    // ------------------------------------------------------------ 会话页
    private val sessionsHost = object : SessionsHost {
        override fun onNewConversation() = newChat()
        override fun onOpen(c: Conversation) = switchTo(c)
        override fun onDelete(c: Conversation) {
            store.delete(c.id)
            toast(getString(R.string.toast_deleted))
            loadActiveConversation()
            refreshSessionList()
        }
    }

    private fun setupSessionPage() {
        sessionsBinder = binders.bind { SessionsBinder(sessions, store, sessionsHost) }
        sessionsBinder.setup()
    }

    private fun refreshSessionList() {
        if (::sessionsBinder.isInitialized) sessionsBinder.refresh()
    }

    private fun newChat() {
        // 新建 = 从零开始：**先挂断上一轮通话**，否则新会话一开口还占着麦，
        // 用户也分不清「这是新建的」还是「还在原来那条」。
        val wasCalling = micOn
        if (wasCalling) setCalling(false)
        activateConversation(create = true, reason = "新建对话", hungUpCall = wasCalling)
        syncMicIcon()
        toast(getString(if (wasCalling) R.string.toast_new_chat_hangup else R.string.toast_new_chat))
    }

    private fun switchTo(c: Conversation) {
        if (c.id == store.active().id) {
            binding.navBar.selectedItemId = R.id.nav_chat
            return
        }
        activateConversation(create = false, target = c, reason = "切换会话")
    }

    /**
     * 会话激活唯一入口：新建 / 切到指定会话 → 载入界面 → 按该会话重新握手 → 回对话页。
     *
     * 新建与切换的差异只留在调用方：新建要先挂断通话并给 toast，切到当前会话直接返回；
     * 这里只管「切换前后必须一样的那四步」，别让两处再各自跑一遍。
     *
     * [hungUpCall] 只用于决策日志（挂断发生在调用方，这里读不到已清掉的 micOn）。
     */
    private fun activateConversation(
        create: Boolean,
        target: Conversation? = null,
        reason: String,
        hungUpCall: Boolean = false,
    ) {
        if (create) store.create() else target?.let { store.setActive(it.id) }
        // 现场取证：会话切错/重建丢历史时，先看这一行（只记 id 与布尔，不记内容）
        VoiceLog.log(
            "会话激活 | 输入: 来源=${if (create) "新建" else "切换"} 目标=${store.active().id}" +
                " 强制重连=$connected 挂断通话=$hungUpCall | 结论: 已激活 | 原因: $reason"
        )
        loadActiveConversation()
        reconnectWithCurrentSession(reason)
        binding.navBar.selectedItemId = R.id.nav_chat
    }

    /** 切换/新建会话、改覆盖项后：用该会话的 id + 历史重新握手（服务端据此重建 LLM 上下文）。 */
    private fun reconnectWithCurrentSession(reason: String = "重连") {
        if (!connected) return
        // 换配置重连是排障高发区：把「为什么连、连去哪」写进日志，别再让人对着空白猜
        VoiceLog.log("连接服务（$reason）：${Prefs.host(this).substringBefore('?')}")
        connectEngine(Prefs.host(this))
    }

    private fun connectEngine(host: String) {
        val conv = store.active()
        store.maxKeep = MAX_SESSIONS
        val ov = Prefs.overrides(this)
        // 上下文轮数是「大脑」面板里的 provider 参数（服务端声明才有）；没选过 = 服务端缺省 20
        val turns = Prefs.params(this)["llm"]?.get("history_turns")?.toIntOrNull() ?: 20
        // 握手键优先用服务端签发的会话键：reset 换键后重连必须接回新链，
        // 否则又回到被污染的旧 conversation（本地 id 仍是台账主键，不参与上游）。
        connConvId = conv.id
        service?.connect(
            host, Prefs.token(this), conv.serverId ?: conv.id, store.historyFor(conv.id, turns), ov
        )
    }

    private fun loadActiveConversation() {
        // 切会话前先把未画出的尾巴丢掉：换会话时整屏重绑，留着只会在新会话上多吐一帧。
        // 已收到的全文在 [streamText] 里，切回来照样接得上。
        chatBinder.dropFrame()
        val conv = store.active()
        store.maxKeep = MAX_SESSIONS
        chatBinder.replaceAll(conv.messages)
        // 切回「正在出答案」的那条会话：把已收到的半截接回去，别从第二句开始
        val restore = reduceRestore(
            RestoreSnapshot(
                activeId = conv.id,
                messageCount = conv.messages.size,
                streamConvId = turn.streamConvId,
                streamTextEmpty = turn.streamText.isEmpty(),
                lastState = lastState,
                micOn = micOn,
                turnConvId = turn.turnConvId,
                pendingConvId = turn.pendingConvId,
            )
        )
        if (restore.replayStreamText) {
            chatBinder.appendStreamText(turn.streamText.toString())
        } else if (restore.showTyping) {
            // 正在想、且这是本轮归属：把三点补回来（State 事件不会为切回来再补发一次）
            chatBinder.showTyping()
        }
        syncChatTitle()
        chatBinder.setEmptyVisible(restore.emptyVisible)
    }

    private fun refreshEmpty() = chatBinder.refreshEmpty()

    /** 消息流判定输入：归属字段 + adapter 的「有未定稿字幕」标志（不暴露 Msg）。 */
    private fun chatSnap(): ChatSnapshot =
        turn.snapshot(store.active().id, chatBinder.hasPartialUser())

    /** 按 reduceChat 的指令顺序执行副作用：顺序与搬码前 render / onTranscript 完全一致。 */
    private fun applyChatStep(step: ChatStep) {
        turn.applyStep(step)
        step.actions.forEach { a ->
            when (a) {
                ChatAction.ShowTyping -> chatBinder.showTyping()
                ChatAction.HideTyping -> chatBinder.hideTyping()
                ChatAction.DropPartialUser -> chatBinder.dropPartialUser()
                is ChatAction.CommitPartialUser -> chatBinder.commitPartialUser(a.text)
                is ChatAction.ShowPartialUser -> chatBinder.showPartialUser(a.text)
                is ChatAction.AddUserBubble -> chatBinder.addUserBubble(a.text)
                is ChatAction.ReplaceLastUserBubble -> chatBinder.replaceLastUserBubble(a.text)
                // 高频 delta 先攒一帧再画（帧合流在 ChatBinder 内）
                is ChatAction.PushDelta -> chatBinder.pushDelta(a.text)
                ChatAction.FlushFrame -> chatBinder.flushFrame()
                ChatAction.DropFrame -> chatBinder.dropFrame()
                is ChatAction.FinalizeStream -> chatBinder.finalizeStream(a.text)
                is ChatAction.MarkInterrupted -> chatBinder.markInterrupted(a.canMarkLast)
                ChatAction.EndStream -> chatBinder.endStreamOnInterrupt()
                is ChatAction.PersistAppend -> store.append(a.convId, a.role, a.text)
                is ChatAction.PersistReplaceLastUser -> store.replaceLastUser(a.convId, a.text, TYPE_TEXT)
                ChatAction.RefreshEmpty -> refreshEmpty()
                is ChatAction.Scroll -> scrollChat(force = a.force)
            }
        }
    }

    /**
     * 连接状态归约：快照 → 指令。各个 sync 方法只 apply 自己那条，
     * 判断本身在 [reduceConn]（纯函数，可 JVM 测）。
     */
    private fun connCmds(): List<UiCommand> =
        reduceConn(connState, micOn, busyOwner, lastState, micAllowed = micAllowedNow())

    /**
     * 对话页标题：**连接状态只在小点上表达**（绿=在线 / 红=离线），文字只说通话模式。
     * 这样顶栏不再「标题说一遍连接、状态条又说一遍未连接」。
     *
     * 红点之外再压暗文字颜色：色弱或强光下分不清红绿时，也能靠明暗看出离线。
     */
    private fun syncChatTitle() {
        if (curPage != PAGE_CHAT) return
        applyTitle(connCmds().cmd<UiCommand.Title>() ?: return)
    }

    private fun applyTitle(c: UiCommand.Title) {
        // 标题只说通话模式；离线/连接中由红黄小点 + 状态条表达（别让同一件事说两遍）
        val dotColor = getColor(c.dotColorRes)
        val text = SpannableString("● ${getString(c.label)}")
        text.setSpan(
            ForegroundColorSpan(dotColor),
            0, 1, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE
        )
        text.setSpan(
            RelativeSizeSpan(0.72f), 0, 1, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE
        )
        if (c.dimmed) {
            text.setSpan(
                ForegroundColorSpan(
                    MaterialColors.getColor(
                        binding.toolbar,
                        com.google.android.material.R.attr.colorOnSurfaceVariant
                    )
                ),
                2, text.length, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE
            )
        }
        binding.toolbar.title = text
    }

    // ------------------------------------------------------------ 日志页
    /**
     * 日志页：连接信息 + 时间线，**复制/分享**给开发者定位。
     * 真机上拿 logcat 的门槛太高（要无线调试配对），这里是唯一零门槛的出口。
     *
     * 形态（2026-11-01 拍板）：单个可选中 TextView —— 长按跨行自由框选，
     * 想复制哪几行复制哪几行；不再是每行一个控件的列表（那个只能整页全量复制）。
     */
    private val logsHost = object : LogsHost {
        override fun connectionFacts() = LogsConnectionFacts(
            online = connected,
            autoConnect = Prefs.autoConnect(this@MainActivity),
            host = Prefs.host(this@MainActivity),
        )

        override fun copyToClipboard(text: String) = copyText(this@MainActivity, "voice-log", text)

        override fun shareText(text: String) =
            shareText(this@MainActivity, text, "知秋语音日志", getString(R.string.log_share_title))

        override fun toast(msg: String) = this@MainActivity.toast(msg)
    }

    private fun setupLogsPage() {
        logsBinder = binders.bind { LogsBinder(logs, logsHost) }
        logsBinder.setup()
    }

    /** 引擎写了新日志：日志页在前台就刷新（300ms 去抖，别让高频行刷爆列表）。 */
    private fun onVoiceLogChanged() {
        if (curPage != PAGE_LOGS) return
        if (::logsBinder.isInitialized) logsBinder.onChanged()
    }

    private fun refreshLogs() {
        if (::logsBinder.isInitialized) logsBinder.refresh()
    }

    // ------------------------------------------------------------ 设置页
    private val settingsHost = object : SettingsHost {
        override fun connSnapshot() = SettingsConnSnapshot(
            menu = ovMenu,
            online = connected,
            card = connCmds().cmd<UiCommand.ConnCard>(),
            canStop = connState.canStop,
            connecting = connState.phase == ConnPhase.CONNECTING,
        )

        override fun connectNow(reason: String, wantMic: Boolean?) =
            this@MainActivity.connectNow(reason, wantMic)

        override fun disconnect() { service?.disconnect() }

        override fun micOn() = this@MainActivity.micOn

        override fun requireRecordPermission() = this@MainActivity.requireRecordPermission()

        override fun setCalling(on: Boolean) = this@MainActivity.setCalling(on)

        override fun applyServicePrefs() {
            service?.applyPrefs()
            // 「通话中屏幕常亮」是宿主窗口的事，服务侧改完要立刻按新开关重算一次
            syncKeepScreenOn()
        }

        override fun onNicknameSaved() {
            chatBinder.renderHello(getString(R.string.chat_hello, Prefs.nickname(this@MainActivity)))
        }

        override fun onOverrideApplied(slot: String) {
            renderSlotStatus()
            syncSpeakControls()
            reconnectWithCurrentSession("改配置「$slot」")
        }

        override fun checkUpdate() = this@MainActivity.checkUpdate()

        override fun toast(msg: String) = this@MainActivity.toast(msg)
    }

    private fun setupSettingsPage() {
        // 先用上次缓存的菜单铺一遍：连不上时设置页也有下拉可选（选择会在下次 hello 生效）
        ovMenu = Prefs.ovMenu(this)
        settingsBinder = binders.bind { SettingsBinder(settings, settingsHost) }
        settingsBinder.setup()
    }

    /** 建链前的显式 commit：输入框还聚焦着（值没落库）也要用最新的地址/口令。 */
    private fun commitConnectionInputs() {
        if (!::settingsBinder.isInitialized) return
        settingsBinder.commitConnectionInputs()
    }

    // ------------------------------------------------------------ 检查更新
    /**
     * 手动检查更新：源是局域网那台语音服务（`/api/update`），地址/token 跟随现有连接配置。
     * 服务端自己从 GitHub 拉包，App 里不出现任何推送凭据。
     */
    private fun checkUpdate() {
        settings.btnCheckUpdate.isEnabled = false
        settings.btnCheckUpdate.setText(R.string.update_checking)
        thread {
            val r = UpdateChecker.check(this, BuildConfig.VERSION_CODE)
            runOnUiThread {
                if (isFinishing || isDestroyed) return@runOnUiThread
                settings.btnCheckUpdate.isEnabled = true
                settings.btnCheckUpdate.setText(R.string.set_check_update)
                when (r) {
                    is CheckResult.NoUpdate -> toast(getString(R.string.update_none))
                    is CheckResult.Failed -> toast(getString(R.string.update_failed, r.message))
                    is CheckResult.Found -> showUpdateDialog(r.info)
                }
            }
        }
    }

    private fun showUpdateDialog(info: UpdateInfo) {
        val mb = sizeMbText(info.size)
        AlertDialog.Builder(this)
            .setTitle(getString(R.string.update_found_title, info.versionName))
            .setMessage(getString(R.string.update_found_msg, mb))
            .setPositiveButton(R.string.update_now) { _, _ -> downloadAndInstall(info) }
            .setNegativeButton(R.string.update_later, null)
            .show()
    }

    /** 后台下载 → SHA-256 校验 → 主线程拉起系统安装器。 */
    private fun downloadAndInstall(info: UpdateInfo) {
        if (!UpdateChecker.canInstall(this)) {
            toast(getString(R.string.update_no_permission))
            UpdateChecker.openInstallSettings(this)
            return
        }
        val dlg = AlertDialog.Builder(this)
            .setTitle(R.string.update_downloading)
            .setCancelable(false)
            .setMessage("0%")
            .show()
        thread {
            try {
                val apk = UpdateChecker.download(this, info) { done, total ->
                    val pct = downloadPercent(done, total)
                    runOnUiThread {
                        if (!isFinishing && !isDestroyed && dlg.isShowing) {
                            dlg.setMessage(getString(R.string.update_progress, pct, done / 1048576, total / 1048576))
                        }
                    }
                }
                runOnUiThread {
                    dlg.dismiss()
                    if (isFinishing || isDestroyed) return@runOnUiThread
                    try {
                        UpdateChecker.install(this, apk)
                    } catch (e: ActivityNotFoundException) {
                        toast(getString(R.string.update_failed, e.message ?: ""))
                    }
                }
            } catch (e: Exception) {
                runOnUiThread {
                    dlg.dismiss()
                    toast(getString(R.string.update_failed, e.message ?: e.javaClass.simpleName))
                }
            }
        }
    }

    // ---------------------------------------------- 按连接覆盖（服务端菜单）
    /**
     * 对话页只读状态行：只拼**引擎显示名**（去掉槽名与括注），且只在实际偏离服务端默认时出现。
     * 全部默认 → 空串（整行隐藏）；离线 → 强制显示并追加「 · 离线」；「读」不写。
     * 判定全在 `domain/overrides.statusValues` / `slotStatusText`（纯函数，可 JVM 测）。
     */
    private fun buildSlotStatusText(): String = slotStatusText(
        values = statusValues(
            online = connected,
            active = activeOv,
            asrProvider = asrProvider,
            menu = ovMenu,
            prefLlm = Prefs.llm(this),
            prefAsr = Prefs.asr(this),
            prefTts = Prefs.tts(this),
        ),
        menu = ovMenu,
        offlineLabel = if (connected) null else getString(R.string.chat_offline),
    )

    private fun bargeIsKeywordNow(): Boolean = bargeIsKeyword(serverBarge.orEmpty())

    /** 把「大脑」简称画到状态条右端：空串 = 不占位（与状态文字同一行）。 */
    private fun renderSlotStatus() {
        val text = buildSlotStatusText()
        binding.tvSlotStatus.text = text
        binding.tvSlotStatus.visibility = if (text.isBlank()) View.GONE else View.VISIBLE
    }

    /** 出声时露出「打断」；关键词模式下状态条同时提示可以说「打断」。 */
    private fun syncSpeakControls() {
        // 挂断后就算服务端还报 speaking，也不许再出现「打断」（电话挂了就没有打断这回事）；
        // 暂停中（麦克风被别的应用占着）同理 —— 判定在 domain/call（可 JVM 测）
        chatBinder.renderBarge(bargeVisible(connected, micOn, busyOwner, lastState))
    }

    /**
     * ready 回显：菜单缓存 + 本连接生效值，并**校正**本地选择。
     *
     * 为什么必须校正：本地存的值可能是旧部署留下的（比如某 provider 被关了），
     * 服务端会把它丢掉；不校正的话界面永远显示一个「选了但没生效」的假状态。
     */
    private fun onOverrideEcho(menu: OverrideMenu, active: ActiveOverrides) {
        ovMenu = menu
        activeOv = active
        // 缓存一份给离线/下次启动用（空菜单不覆盖，防把上次好数据擦成空）
        if (!menu.isEmpty) {
            Prefs.setOvMenu(this, menu)
            correctLocalChoices(menu, active)
        }
        // 改一个覆盖项会重连，回显的菜单通常与刚才一样：没变就不重画，避免整片槽区连同
        // 输入框重新 inflate（浮动标签会重播一次动画）。真的变了才 setupSlots()。
        if (::settingsBinder.isInitialized) settingsBinder.syncSlotsIfChanged()
        if (::chatBinder.isInitialized) renderSlotStatus()
    }

    /** active 里没有 = 服务端没接受 → 清掉本地选择/参数，界面回到「用默认」。 */
    private fun correctLocalChoices(menu: OverrideMenu, active: ActiveOverrides) {
        listOf("llm", "asr", "tts").forEach { slot ->
            val next = correctedOverride(
                Prefs.slot(this, slot),
                active.slot(slot).takeIf { it.isNotBlank() },
                menu.options(slot),
            ) ?: return@forEach
            Prefs.get(this).edit().putString(Prefs.SLOT_KEYS.getValue(slot), next).apply()
        }
        // 参数按选中引擎声明；服务端撤掉了某个参数（含整槽回落默认）→ 本地同清
        Prefs.params(this).forEach { (slot, kv) ->
            kv.keys.forEach { key ->
                if (active.param(slot, key).isBlank()) Prefs.setParam(this, slot, key, "")
            }
        }
    }

    // ------------------------------------------------------------ 连接
    /**
     * 建链（地址/token 内置，无需输入）。**不再自动跳对话页**（2026-11-01 拍板）：
     * 在哪页点的就留在哪页，连通与否看状态灯和绿字，不许靠跳页暗示。
     *
     * `wantMic`：调用方对麦克风的明确意图。null = 按「自动开麦」缺省（设置页重连走这条），
     * 点通话键接通时传 true —— 不能靠 autoMic 猜，否则用户点了接通却不开麦。
     */
    private fun connectNow(reason: String = "手动", wantMic: Boolean? = null) {
        // 建链前先把高级区里「改完还没失焦」的地址/token 落库：
        // 只有编辑器回车或失焦才保存时，点「重连」会拿旧的地址/口令去连（看着像没生效）。
        commitConnectionInputs()
        val host = Prefs.host(this)
        VoiceLog.log("连接服务（$reason）：${host.substringBefore('?')}")
        service?.applyPrefs()
        connectEngine(host)
        // 自动连麦只按「对话页 + autoMic」缺省；设置页重连不顺手占话筒，
        // 但已经在开麦的（设置页麦克风面板打开过）保持原样，别被重连偷偷关掉
        micOn = wantMic ?: (micOn || (Prefs.autoMic(this) && curPage == PAGE_CHAT))
        service?.setMic(micOn)
        syncMicIcon()
    }

    /** 连接卡 + 重连/断开按钮：数据来自 [connState]，绘制归 [SettingsBinder]。 */
    private fun refreshConnCard() {
        if (::settingsBinder.isInitialized) settingsBinder.renderConn()
    }

    /**
     * 外壳状态条左半，只在对话页可见。
     * 已连接报轮次（聆听中/思考中/说话中）；未连接报「服务：未连接」。
     * 挂断后服务端可能还在推 listening、暂停时轮次也没意义 —— 这两种一律不照搬。
     */
    private fun syncStatusStrip() {
        applyStatus(connCmds())
    }

    /**
     * 状态条最终可见性 = （在对话页 [stripAllowed] 或 [force]）且不是「待机」空闲态。
     * [force] 只给「通话已暂停」用：非对话页也要说明麦克风为什么没在收音。
     */
    private fun applyStripVisibility(idle: Boolean = stripIdle, force: Boolean = false) {
        stripIdle = idle
        binding.llStatusStrip.visibility =
            if ((stripAllowed || force) && !idle) View.VISIBLE else View.GONE
    }

    /** 只在对话页允许显示状态条；由导航计划给出。 */
    private var stripAllowed = false

    /** 当前是否「待机」空闲态（在线且无事发生），决定这条要不要收起来。 */
    private var stripIdle = false

    private fun applyStatus(cmds: List<UiCommand>) {
        val line = statusLine(cmds.cmd<UiCommand.Status>(), cmds.cmd<UiCommand.StatusTurn>() != null)
        if (line == StatusLine.None) return
        binding.tvStatusState.text = when (line) {
            is StatusLine.ArgText -> getString(line.textRes, line.arg)
            is StatusLine.Text -> getString(line.textRes)
            StatusLine.Turn -> chatTurnLabel(lastState)
            StatusLine.None -> return
        }
        // 待机只是「在线且空闲」，不需要用户做任何事：整条收起，别白占一行。
        // 「已暂停 · 已让出麦克风」例外：非对话页也要留着，否则看起来像状态丢了。
        val idle = line is StatusLine.Text && line.textRes == R.string.state_idle
        val suspended = line is StatusLine.Text && line.textRes == R.string.state_suspended
        applyStripVisibility(idle = idle, force = suspended)
        renderStages(line == StatusLine.Turn)
        cmds.cmd<UiCommand.StatusReason>()?.let {
            binding.tvStatusState.text = getString(it.textRes) + " · " + binding.tvStatusState.text
        }
        // 视觉文字照旧（含每秒秒表），但读屏只播粗粒度变化：见 a11yCue
        cmds.cmd<UiCommand.Cue>()?.let { announce(it.cue) }
    }

    /** 三段进度：不在轮次中 → 收起分段，回落到原来的单行文案。 */
    private fun renderStages(inTurn: Boolean) {
        val now = if (inTurn) stageOf(lastState) else null
        if (now != stageNow) {
            stageNow = now
            stageSince = if (now == null) 0L else android.os.SystemClock.elapsedRealtime()
        }
        val elapsed = if (stageSince == 0L) 0L
                      else android.os.SystemClock.elapsedRealtime() - stageSince
        val bar = if (now == null) StageBarState(null) else stageBar(lastState, elapsed)
        binding.llStages.visibility = if (bar.active == null) View.GONE else View.VISIBLE
        binding.tvStatusState.visibility = if (bar.active == null) View.VISIBLE else View.GONE
        val active = bar.active ?: return
        val activeLabel = buildString {
            append(getString(stageLabelRes(active)))
            bar.seconds?.let { append(" ").append(it).append("s") }
        }
        val cells = listOf(
            TurnStage.HEARD to binding.tvStageHeard,
            TurnStage.THINKING to binding.tvStageThought,
            TurnStage.SPEAKING to binding.tvStageSpoken,
        )
        for ((stage, tv) in cells) {
            val on = stage == active
            tv.alpha = if (on) 1f else 0.38f
            tv.text = if (on) activeLabel else getString(stageLabelRes(stage))
        }
    }

    /**
     * 读屏播报唯一入口：相同文案不重复播（连续 state 事件不刷屏），
     * [A11yCue.NONE] = 本状态不播，同时清掉去重标记，让下一次同类状态能再播一次。
     */
    private fun announce(cue: A11yCue) {
        if (cue == A11yCue.NONE) {
            a11yLastCue = A11yCue.NONE
            return
        }
        if (cue == a11yLastCue) return
        a11yLastCue = cue
        binding.tvA11y.text = getString(cueRes(cue))
    }

    private fun cueRes(cue: A11yCue): Int = when (cue) {
        A11yCue.OFFLINE -> R.string.a11y_offline
        A11yCue.CONNECTING -> R.string.a11y_connecting
        A11yCue.PAUSED -> R.string.a11y_paused
        A11yCue.LISTENING -> R.string.a11y_listening
        A11yCue.SPEAKING -> R.string.a11y_speaking
        A11yCue.NONE -> R.string.a11y_hangup   // 不会走到：NONE 在 announce 里已提前返回
    }

    /** 事件型播报（如挂断）：不参与状态去重，播完把去重标记清空。 */
    private fun announceText(res: Int) {
        a11yLastCue = A11yCue.NONE
        binding.tvA11y.text = getString(res)
    }

    /** 「思考中」扫光条：先等 300ms 再淡入，快回复不闪；离开 thinking 立刻收起。 */
    private fun setThinkingBar(on: Boolean) {
        if (!on) {
            binding.flThinking.removeCallbacks(showThinkingBar)
            thinkingPending = false
            thinkingAnim?.cancel()
            thinkingAnim = null
            binding.flThinking.visibility = View.GONE
            binding.flThinking.alpha = 1f
            return
        }
        if (thinkingAnim != null || thinkingPending) return   // 已经在扫 / 正在等，别重复排队
        thinkingPending = true
        binding.flThinking.postDelayed(showThinkingBar, THINKING_BAR_DELAY_MS)
    }

    private fun showThinkingBarNow() {
        thinkingPending = false
        if (thinkingAnim != null || binding.flThinking.visibility == View.VISIBLE) return
        binding.flThinking.alpha = 0f
        binding.flThinking.visibility = View.VISIBLE
        binding.flThinking.animate().alpha(1f).setDuration(150).start()
        // 宽度取屏幕宽：布局可能还没量完，不能依赖 flThinking.width
        val screenW = resources.displayMetrics.widthPixels.toFloat()
        val barW = binding.vThinkingBar.layoutParams.width.toFloat()
        thinkingAnim = ValueAnimator.ofFloat(-barW, screenW).apply {
            duration = 1100
            interpolator = LinearInterpolator()
            repeatCount = ValueAnimator.INFINITE
            addUpdateListener { binding.vThinkingBar.translationX = it.animatedValue as Float }
            start()
        }
    }

    /**
     * 状态条第二行的麦克风面板（和服务连接分开）：绿=本 App 正在用；红=被其它 App 占用
     * （已闭麦让路）；灰=关着。用户不用猜「为什么没声音」。
     */
    private fun syncBusyStrip() {
        applyMicStrip(callCmds().cmd<UiCommand.MicStrip>() ?: return)
    }

    /** 通话态归约：麦克风面板 + 思考条。判断在 [reduceCall]（纯函数，可 JVM 测）。 */
    private fun callCmds(state: String = lastState): List<UiCommand> =
        reduceCall(micOn, busyOwner, state, curPage == PAGE_CHAT)

    private fun applyMicStrip(c: UiCommand.MicStrip) {
        val dot = when (c.dotTone) {
            MicTone.SELF -> getColor(R.color.state_ok)
            MicTone.OTHER -> getColor(R.color.state_err)
            MicTone.NONE -> MaterialColors.getColor(binding.root,
                com.google.android.material.R.attr.colorOutline)
        }
        // 对话页只留一个话筒图标：颜色即状态（绿=在用/红=被占用/灰=关着），
        // 文字说明交给读屏（contentDescription），不占横向空间（2026-11-08）
        binding.ivMic.imageTintList = ColorStateList.valueOf(dot)
        // 设置页卡片标题已经是「麦克风」，状态行只写「状态：…」
        settings.vMicDot.backgroundTintList = ColorStateList.valueOf(dot)
        settings.tvMicState.text = getString(c.settingsText)
        val held = c.clickable
        if (::chatBinder.isInitialized) chatBinder.renderMicHold(c.holdVisible)
        binding.llBusy.isClickable = held
        // 命中区：被占用时这块是「点此恢复开麦」的可点入口，必须够 48dp；
        // 用 minimumHeight 而不是 padding —— padding 会把状态条常态撑高，
        // 这里只在可点态生效，未占用立即归零，布局其余时间不受影响。
        binding.llBusy.minimumHeight =
            if (held) (48 * resources.displayMetrics.density).toInt() else 0
        binding.llBusy.minimumWidth =
            if (held) (48 * resources.displayMetrics.density).toInt() else 0
        // 读屏：可点时说明「能恢复」，并在节点角色上报成按钮；不可点时只报事实
        binding.llBusy.contentDescription = getString(
            if (held) R.string.a11y_busy_restore else R.string.a11y_busy,
            settings.tvMicState.text,
        )
        ViewCompat.setAccessibilityDelegate(
            binding.llBusy,
            if (held) object : androidx.core.view.AccessibilityDelegateCompat() {
                override fun onInitializeAccessibilityNodeInfo(
                    host: View,
                    info: androidx.core.view.accessibility.AccessibilityNodeInfoCompat,
                ) {
                    super.onInitializeAccessibilityNodeInfo(host, info)
                    info.className = "android.widget.Button"
                }
            } else null,
        )
    }

    // ------------------------------------------------------------ 引擎 → UI
    private fun render(ui: VoiceEngine.Ui) {
        when (ui) {
            is VoiceEngine.Ui.State -> {
                lastState = ui.v
                // 挂断后不许再摆「思考中/说话中」这类通话内状态（服务端可能在途推来）
                val thinking = callCmds(ui.v).cmd<UiCommand.ThinkingBar>()?.on == true
                armThinkingClock(thinking || stageOf(ui.v) != null)
                setThinkingBar(thinking)
                settingsBinder.renderDiagTiming(diagTimingText(meter.snapshot(), stateLabel(ui.v)))
                applySurfaces(RenderKind.STATE)
                // 思考 = 挂「· · ·」三点气泡；挂摘判定在 reduceChat（纯函数，可 JVM 测）
                applyChatStep(reduceChat(ChatEvent.State(ui.v), chatSnap(), VoiceLog::log))
            }
            is VoiceEngine.Ui.Warming -> {
                // 切档预热期间麦是哑的：必须在主界面说清「在加载、约几秒」，
                // 不能让用户对着没反应的麦自己猜（2026-11-12 现场反馈）。
                if (ui.state == "ready") {
                    if (lastState == "listening") {
                        applyStatus(listOf(UiCommand.Status(R.string.state_listening)))
                    }
                } else if (ui.state == "failed") {
                    // 服务端不会替用户换档（可能付费）：这里只提示「去设置里自己切」
                    applyStatus(listOf(UiCommand.Status(R.string.state_asr_failed)))
                } else {
                    val sec = (((ui.etaMs ?: 3000L) + 999) / 1000).toInt().coerceAtLeast(1)
                    applyStatus(listOf(UiCommand.Status(R.string.state_asr_warming, sec)))
                }
            }
            is VoiceEngine.Ui.Meta -> {
                settingsBinder.renderDiagMeta(ui.text)
                ui.llmProvider?.let { serverLlm = it }
                ui.bargeMode?.let { serverBarge = it }
                ui.asrProvider?.let { asrProvider = it }
                // 关键词表只缓存服务端真下发过的那份（空列表不覆盖上次好数据）
                if (ui.bargeKeywords.isNotEmpty()) Prefs.setBargeKeywords(this, ui.bargeKeywords)
                if (curPage == PAGE_SETTINGS) settingsBinder.renderBargeHint()
                if (::chatBinder.isInitialized) renderSlotStatus()
                applySurfaces(RenderKind.META)
            }
            is VoiceEngine.Ui.Log -> if (ui.isErr) toast(ui.text)
            is VoiceEngine.Ui.User -> onTranscript(ui.text, ui.final)
            is VoiceEngine.Ui.AiDelta -> {
                // 归属 / 累积 / 是否画 的判定在 reduceChat；帧合流仍在 apply 侧（R2 再搬）
                meter.onFirstDelta()
                applyChatStep(reduceChat(ChatEvent.Delta(ui.text), chatSnap(), VoiceLog::log))
            }
            is VoiceEngine.Ui.AiDone -> {
                applyChatStep(reduceChat(ChatEvent.Done(ui.text, ui.displayText), chatSnap(), VoiceLog::log))
                meter.finish()?.let { settingsBinder.renderDiagTiming(it.text()) }
            }
            is VoiceEngine.Ui.InboundMedia -> saveInbound(ui)
            is VoiceEngine.Ui.Interrupted -> if (::chatBinder.isInitialized) {
                // 出声期被打断：有在途流标在途流，否则标最后一条已定稿回答。
                // 思考期没有音频、也没有说出口的内容，不能把上一条正常回答标成「已打断」。
                // 同时封口旧气泡并清空在途归属 —— 否则下一轮回答会续写进上一条气泡。
                val snap = chatSnap()
                val speaking = lastState == "speaking"
                VoiceLog.log(
                    "打断收尾 | 输入: 状态=$lastState 在途=${snap.streamConvId ?: "无"} " +
                        "有在途全文=${!snap.streamTextEmpty} " +
                        "结论: 标记=${if (speaking) "出声期(在途流优先/否则最后一条)" else "思考期不标"}" +
                        "/封口旧气泡/清在途归属"
                )
                applyChatStep(reduceChat(ChatEvent.Interrupt(speaking), snap, VoiceLog::log))
            }
            is VoiceEngine.Ui.Sentence -> if (::chatBinder.isInitialized) chatBinder.onSentence(ui.i, ui.text)
            is VoiceEngine.Ui.SentenceSpeaking -> if (::chatBinder.isInitialized) chatBinder.onSentenceSpeaking(ui.i)
            is VoiceEngine.Ui.AiAudio -> meter.onFirstAudio()
            is VoiceEngine.Ui.AudioRes -> {
                busyOwner = ui.owner
                applySurfaces(RenderKind.AUDIO_RES)
            }
            is VoiceEngine.Ui.SessionId -> adoptServerSessionId(ui.id)
            is VoiceEngine.Ui.Hangup -> {
                // 挂断（或麦克风被别的应用占走）：把界面收回「未通话」，别留通话内的残留
                micOn = false
                endCallUi()
                applySurfaces(RenderKind.HANGUP)
            }
            is VoiceEngine.Ui.Overrides -> onOverrideEcho(ui.menu, ui.active)
            is VoiceEngine.Ui.SlotFailed -> showSlotFailed(ui)
            is VoiceEngine.Ui.Level -> meter.onLevel(ui.rms)
            is VoiceEngine.Ui.PlayLevel -> chatBinder.renderLevel(ui.rms)
            is VoiceEngine.Ui.Connecting -> {
                // 服务已把本条事件落到它的 conn 真源；这里只重画（不自持第二份）
                applySurfaces(RenderKind.CONNECTING)
            }
            is VoiceEngine.Ui.Connected -> {
                // 重连成功后引擎会自己把麦恢复（micWanted 一直没丢），这里只读服务端真值，
                // 不再拿界面自己的旧值兜底（第二真源会把挂断后的状态还原回去）
                if (ui.ok) {
                    service?.let { micOn = it.micOn() }
                    // ready 的 Meta 可能先于 Connected 到达：这里再画一次，保证去掉「 · 离线」
                    renderSlotStatus()
                    slotFailOnce.reset()   // 新的连接重新计数：档没切就还该提示
                } else {
                    micOn = false
                    turn.reset()               // 断链后在途轮次作废，别再写回旧会话
                    serverLlm = null
                    serverBarge = null
                    asrProvider = null
                    activeOv = ActiveOverrides()
                    armThinkingClock(false)
                    syncSpeakControls()
                    setThinkingBar(false)          // 断链瞬间把扫光条也收掉
                    chatBinder.hideTyping()   // 断链瞬间摘掉三点，别留个永远「在想」的假相
                    chatBinder.dropPartialUser()
                    chatBinder.dropFrame()          // 断链后不许再吐任何尾帧
                    renderSlotStatus()   // 离线：状态行改按本地选择 + 「 · 离线」
                }
                applySurfaces(RenderKind.CONNECTED)
            }
        }
    }

    /**
     * 采纳服务端签发的会话键：只写给「发起这次连接」的那条会话，并落盘。
     * 服务端 reset 会换键；不采纳就会在下次重连把旧键带回去，接回被污染的旧链。
     */
    private fun adoptServerSessionId(id: String?) {
        val sid = id?.trim().orEmpty()
        val convId = connConvId ?: return
        if (sid.isEmpty()) return
        store.setServerId(convId, sid)
    }

    /** D1：按 [renderSurfaces] 的契约顺序执行共享同步面（顺序是数据，不是分支里的隐式约定）。 */
    private fun applySurfaces(kind: RenderKind) {
        renderSurfaces(kind).forEach { s ->
            when (s) {
                RenderSurface.RIPPLE -> syncRipple()
                RenderSurface.STATUS -> syncStatusStrip()
                RenderSurface.SPEAK -> syncSpeakControls()
                RenderSurface.BUSY -> syncBusyStrip()
                RenderSurface.MIC -> syncMicIcon()
                RenderSurface.UI -> syncUi()
                RenderSurface.CONN -> refreshConnCard()
                RenderSurface.LOGS -> if (curPage == PAGE_LOGS) refreshLogs()
            }
        }
    }

    /** 服务端 MEDIA: 推下来的图片/视频：落进**本轮发起**的会话，点开用系统查看。 */
    private fun saveInbound(ui: VoiceEngine.Ui.InboundMedia) {
        val convId = store.answerOwner(turn.turnConvId, store.active().id) ?: return
        thread(name = "save-inbound") {
            val named = try {
                mediaSink.save(ui.name, ui.kind, ui.bytes)
            } catch (_: Exception) {
                runOnUiThread {
                    if (isDestroyed) return@runOnUiThread
                    toast(if (ui.kind == "video") "视频没存下来" else "图片没存下来")
                }
                return@thread
            }
            runOnUiThread {
                // 同上：媒体落盘可能晚于 onDestroy，销毁后不再写气泡
                if (isDestroyed) return@runOnUiThread
                val type = if (ui.kind == "video") TYPE_VIDEO else TYPE_IMAGE
                store.append(convId, ROLE_ASSISTANT, named.absolutePath, type)
                if (store.active().id == convId) {
                    chatBinder.hideTyping()
                    chatBinder.insertInbound(Msg(ROLE_ASSISTANT, named.absolutePath, type = type))
                    refreshEmpty()
                    scrollChat()
                }
            }
        }
    }

    private fun openInbound(path: String, mime: String) {
        val file = File(path)
        if (!file.isFile) return
        if (openFile(this, file, mime) == OpenFileResult.NO_HANDLER) {
            toast(if (mime.startsWith("video")) "没有能播放这段视频的应用" else "没有能打开这张图片的应用")
        }
    }

    /**
     * 语音字幕：final=false 只改气泡不落库；final=true 才写入会话。
     * 空的定稿 = 这句作废（咳嗽），撤掉未定稿气泡。
     *
     * 归属（[pendingConvId]）在**开口那一刻**捕获；切走会话后定稿照样写回原会话，
     * 但不许再画到新会话的气泡流里（旧实现回读 active()，回声会串会话）。
     */
    private fun onTranscript(text: String, final: Boolean) {
        applyChatStep(reduceChat(ChatEvent.Transcript(text, final), chatSnap(), VoiceLog::log))
    }

    /**
     * 思考态在对话页写成「思考中 · 豆包 · 3秒」。
     * 档位优先用用户选的覆盖，否则用 ready 回显的实际大脑。
     */
    private fun chatTurnLabel(v: String): String = when (turnLabelKind(v, bargeIsKeywordNow())) {
        TurnLabelKind.SPEAKING_HINT -> getString(R.string.state_speaking_hint)
        TurnLabelKind.STATE -> stateLabel(v)
        TurnLabelKind.THINKING -> ThinkingStatus.line(
            brainShortLabel(),
            ThinkingStatus.elapsedSec(thinkingSince, android.os.SystemClock.elapsedRealtime()),
        )
    }

    private fun brainShortLabel(): String {
        val key = Prefs.llm(this).ifBlank { serverLlm.orEmpty() }
        val id = brainShortRes(key)
        return if (id != 0) getString(id) else key
    }

    private val thinkingTick = object : Runnable {
        override fun run() {
            if (stageNow == null) return
            syncStatusStrip()
            binding.tvStatusState.postDelayed(this, 1000L)
        }
    }

    private fun armThinkingClock(on: Boolean) {
        binding.tvStatusState.removeCallbacks(thinkingTick)
        if (!on) {
            thinkingSince = 0L
            return
        }
        if (thinkingSince == 0L) thinkingSince = android.os.SystemClock.elapsedRealtime()
        binding.tvStatusState.postDelayed(thinkingTick, 1000L)
    }

    private fun stateLabel(v: String): String {
        val id = turnStateRes(v)   // 与通知栏同一张表，别两处各写一份
        return if (id != 0) getString(id) else v
    }

    /**
     * 标题栏通话键（48dp 触控 / 32dp 图形盒；通话中的红圆按「新建」⊕ 的墨迹口径取 24dp）：
     * 未通话=浅色线条听筒、建链中=进行中指示、通话中=红色实心挂断。
     *
     * 三态只读既有 `micOn` + 连接相位（[connState]），不另存一份 UI 状态；
     * 通话中优先于建链中 —— 重连期间也必须能挂断（挂断键常驻，随时可点）。
     */
    private fun renderCallKey() {
        // 先定显隐再取 actionView：菜单项被收起时 actionView 可能还没挂上。
        // 对话页常驻；会话/日志页只在「通话暂停（让出了麦克风）」时保留，用来挂断与解释状态；
        // 设置页仍按原口径收起（它自带麦克风面板）。
        val callKeyVisible = curPage == PAGE_CHAT || (micOn && !pageAllowsMic(curPage))
        binding.toolbar.menu.findItem(R.id.action_call)?.isVisible = callKeyVisible
        val action = callActionView() ?: return
        val glyph = action.findViewById<ImageView>(R.id.icCallGlyph)
        val circle = action.findViewById<View>(R.id.vCallCircle)
        val progress = action.findViewById<View>(R.id.pbCallConnecting)
        // 通话键外观用「真的在收音吗」：页面/前台允许，且没被别的 App 占着（焦点丢失）。
        // 状态条仍用 micAllowedNow()，让「被占用」显示 PAUSED 而不是 SUSPENDED。
        val micAllowed = micAllowedNow() && busyOwner != "other"
        applyCallKey(
            callKeyVisual(micOn, connected, connState.phase == ConnPhase.CONNECTING, micAllowed),
            object : CallKeyTarget {
                override fun setEnabled(enabled: Boolean) {
                    action.isEnabled = enabled
                }

                override fun setLabel(resId: Int) {
                    action.contentDescription = getString(resId)
                }

                override fun setGlyph(glyphRes: Int, tintError: Boolean) {
                    glyph.setImageResource(glyphRes)
                    glyph.imageTintList = ColorStateList.valueOf(
                        MaterialColors.getColor(
                            glyph,
                            if (tintError) com.google.android.material.R.attr.colorOnError
                            else com.google.android.material.R.attr.colorOnSurfaceVariant,
                        )
                    )
                }

                override fun setCircle(visible: Boolean, active: Boolean) {
                    circle.visibility = if (visible) View.VISIBLE else View.GONE
                    if (visible) circle.setBackgroundResource(
                        if (active) R.drawable.bg_call_hangup else R.drawable.bg_call_outline
                    )
                }

                override fun showProgress(show: Boolean) {
                    progress.visibility = if (show) View.VISIBLE else View.GONE
                }

                override fun showGlyph(show: Boolean) {
                    glyph.visibility = if (show) View.VISIBLE else View.GONE
                }
            },
        )
    }

    /** 通话键视图（actionLayout 不是菜单项点击路径，监听挂在视图本身）。 */
    private fun callActionView(): View? =
        binding.toolbar.menu.findItem(R.id.action_call)?.actionView

    private fun bindCallKey() {
        callActionView()?.setOnClickListener { chatHost.onMicClicked() }
    }

    /** 麦克风状态同步：标题栏通话键、设置页开关、通话标题、涟漪带一起刷新。 */
    private fun syncMicIcon() {
        renderCallKey()
        // 设置页「麦克风面板」的开关跟同一个 micOn 走：两边永远是同一份状态
        if (::settingsBinder.isInitialized) settingsBinder.setMicChecked(micOn)
        syncChatTitle()
        syncRipple()
        syncKeepScreenOn()
    }

    /**
     * 通话中屏幕常亮：只在「已接通 + 当前页允许占麦 + 前台 + 开关开着」时加
     * `FLAG_KEEP_SCREEN_ON`；任一条件不成立立刻清掉，恢复系统休眠。
     * 只作用在 Activity 窗口（官方口径）；窗口不可见时系统自动失效，不存在漏释放。
     */
    private fun syncKeepScreenOn() {
        val onChatPage = curPage == PAGE_CHAT
        val foreground = lifecycle.currentState.isAtLeast(androidx.lifecycle.Lifecycle.State.RESUMED)
        val prefOn = Prefs.keepScreenOn(this)
        val on = keepsScreenOn(micOn, onChatPage, foreground, prefOn)
        if (on) window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        else window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        if (on != keepScreenOnNow) {
            keepScreenOnNow = on
            VoiceLog.log(
                "屏幕常亮 · ${if (on) "on" else "off"} · 通话=$micOn 对话页=$onChatPage " +
                    "前台=$foreground 开关=$prefOn"
            )
        }
    }

    /**
     * 顶部涟漪带只在「通话中 · 知秋说话中」出现。
     * 其余状态一律退出动画：聆听/思考时静止，正文区不被持续微动干扰（2026-11-02 拍板）。
     */
    private fun syncRipple() {
        chatBinder.renderRipple(rippleActive(micOn, busyOwner, lastState))
    }

    private fun syncUi() {
        if (!::settingsBinder.isInitialized) return
        settingsBinder.renderConnectionButtons(
            canStop = connState.canStop,
            connecting = connState.phase == ConnPhase.CONNECTING,
        )
    }

    /**
     * 用户选中的档位（听 / 说 / 大脑）装配失败：**服务端不换档**（可能是有额度或付费的一档），
     * 这里弹一次提示框，把「哪个档、为什么」说清，由用户自己去设置页改选。
     * 去重交给 [SlotFailure.Once]：同一次连接里同一槽位只弹一次（大脑档每轮都可能重报）。
     */
    private fun showSlotFailed(ui: VoiceEngine.Ui.SlotFailed) {
        if (isFinishing || isDestroyed) return
        if (slotFailOnce.claim(ui.component) == null) return
        AlertDialog.Builder(this)
            .setTitle(R.string.slot_failed_title)
            .setMessage(ui.text)
            .setPositiveButton(R.string.slot_failed_go_settings) { _, _ ->
                binding.navBar.selectedItemId = R.id.nav_settings
            }
            .setNegativeButton(R.string.slot_failed_ok, null)
            .show()
    }

    /**
     * 断线重连会周期性蹦同一句错误：后台不弹、同一句 15s 内只弹一次。
     * 2026-11-01 反馈「WS 一断就一直弹，关掉 App 还在弹」—— 重连上限在 VoiceEngine 里治，
     * 这里再挡一道，保证只剩「第一次断了」那一下。
     */
    private fun toast(msg: String) {
        if (!lifecycle.currentState.isAtLeast(androidx.lifecycle.Lifecycle.State.RESUMED)) return
        val now = android.os.SystemClock.elapsedRealtime()
        if (msg == lastToastMsg && now - lastToastAt < 15_000L) return
        lastToastMsg = msg
        lastToastAt = now
        Toast.makeText(this, msg, Toast.LENGTH_SHORT).show()
    }

    private companion object {
        /** 会话保留上限：固定 10 条（原 adv.max_sessions 已下线，不再读 Prefs）。 */
        const val MAX_SESSIONS = 10

        const val PAGE_CHAT = Page.CHAT
        const val PAGE_SESSIONS = Page.SESSIONS
        const val PAGE_LOGS = Page.LOGS
        const val PAGE_SETTINGS = Page.SETTINGS
        /** 思考中扫光条的延迟：300ms 内就回复完的请求，不闪这一下。 */
        const val THINKING_BAR_DELAY_MS = 300L
    }
}
