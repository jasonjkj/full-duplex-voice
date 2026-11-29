package com.zhiqiu.voice.feature.logs

import android.os.SystemClock
import android.view.View
import com.zhiqiu.voice.R
import com.zhiqiu.voice.common.listener.ListenerScope
import com.zhiqiu.voice.common.listener.PageBinder
import com.zhiqiu.voice.databinding.PageLogsBinding
import com.zhiqiu.voice.shared.diagnostics.VoiceLog

/**
 * 日志页需要的连接信息快照。
 *
 * B2 之前 Binder 直接读 `Prefs.host/autoConnect`，把「页面装配」钉在了全局配置上；
 * 改为由装配方（Activity）读一次配置后注入，Binder 只负责排版与动作。
 */
data class LogsConnectionFacts(
    val online: Boolean,
    val autoConnect: Boolean,
    val host: String,
)

/** 日志头部的状态文案：在线 > 自动连接中（离线）> 纯离线。纯函数，JVM 可测。 */
fun logsStateRes(facts: LogsConnectionFacts): Int = when {
    facts.online -> R.string.log_state_online
    facts.autoConnect -> R.string.log_state_offline_auto
    else -> R.string.log_state_offline
}

/** 日志页需要 Activity 做的动作（剪贴板 / 分享 / 提示）。 */
interface LogsHost {
    fun connectionFacts(): LogsConnectionFacts
    fun copyToClipboard(text: String)
    fun shareText(text: String)
    fun toast(msg: String)
}

/**
 * 日志页装配（V2）：复制 / 分享 / 清空 + 时间线刷新。
 *
 * 生命周期同 [com.zhiqiu.voice.feature.sessions.SessionsBinder]：只持引用、[detach] 幂等、唯一调用点 `onDestroy`。
 */
class LogsBinder(
    views: PageLogsBinding,
    host: LogsHost,
) : PageBinder {
    private val scope = ListenerScope()
    private var views: PageLogsBinding? = views
    private var host: LogsHost? = host
    /** 300ms 去抖的本地时刻：只用于「别让高频行刷爆列表」，不是业务状态。 */
    private var lastRefreshAt = 0L

    fun setup() {
        val b = views ?: return
        b.btnCopyLog.setOnClickListener(scope.guard { _: View ->
            val text = dump()
            host?.copyToClipboard(text)
            host?.toast(b.root.context.getString(R.string.log_copied))
        })
        b.btnShareLog.setOnClickListener(scope.guard { _: View ->
            host?.shareText(dump())
        })
        b.btnClearLog.setOnClickListener(scope.guard { _: View ->
            VoiceLog.clear()
            refresh()
        })
        refresh()
    }

    /** 引擎写了新日志：日志页在前台才刷新（300ms 去抖）。 */
    fun onChanged() {
        val now = SystemClock.elapsedRealtime()
        if (now - lastRefreshAt < 300L) return
        refresh()
    }

    fun refresh() {
        val b = views ?: return
        lastRefreshAt = SystemClock.elapsedRealtime()
        val lines = VoiceLog.snapshot()
        b.tvLogEmpty.visibility = if (lines.isEmpty()) View.VISIBLE else View.GONE
        b.tvLogStatus.text = b.root.context.getString(R.string.log_host) + "：" +
            (host?.connectionFacts()?.host ?: "")
        // 最新在最上面：停在顶端就跟滚保持顶端；用户往下翻看旧记录时绝不拽回去
        val atTop = b.svLogs.scrollY <= 40
        b.tvLogText.text = VoiceLog.text()
        if (atTop) b.svLogs.post { b.svLogs.fullScroll(View.FOCUS_UP) }
    }

    /** 复制/分享用：先带连接信息（状态 + 服务地址），再跟整条时间线。 */
    private fun dump(): String {
        val b = views ?: return ""
        val facts = host?.connectionFacts() ?: return ""
        val head = b.root.context.getString(logsStateRes(facts)) + "；" +
            b.root.context.getString(R.string.log_host) + "：" + facts.host
        return head + "\n\n" + VoiceLog.text()
    }

    override fun detach() {
        if (!scope.alive) return
        views?.btnCopyLog?.setOnClickListener(null)
        views?.btnShareLog?.setOnClickListener(null)
        views?.btnClearLog?.setOnClickListener(null)
        scope.detach()
        host = null
        views = null
    }
}
