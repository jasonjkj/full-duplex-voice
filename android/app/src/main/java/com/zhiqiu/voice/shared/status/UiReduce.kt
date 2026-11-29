package com.zhiqiu.voice.shared.status

import com.zhiqiu.voice.R

/**
 * UI 指令：归约器的唯一输出形态。
 *
 * 只有数据（资源 id / 布尔 / 枚举），**不持有 View、不取字符串**；
 * 具体 getColor/getString 与控件操作全部留在 Activity / Service 的 apply 侧。
 */
sealed interface UiCommand {
    /** 顶栏标题：通话模式文案 + 小点色 + 离线压暗。 */
    data class Title(val label: Int, val dotColorRes: Int, val dimmed: Boolean) : UiCommand

    /** 设置页连接卡：状态文案 + 灯色 + 正文色调。 */
    data class ConnCard(val text: Int, val dotColorRes: Int, val tone: ConnTone) : UiCommand

    /** 外壳状态条：固定文案（[arg] 供 `conn_retry` 这类带参数文案）。 */
    data class Status(val text: Int, val arg: Int? = null) : UiCommand

    /** 外壳状态条：轮次态文案是动态的（思考秒表/关键词打断提示），由 apply 侧格式化。 */
    data object StatusTurn : UiCommand

    /** 外壳状态条：断线原因（追加在「重连中」之后），只在有原因时下发。 */
    data class StatusReason(val textRes: Int) : UiCommand

    /** 通知栏标题里的状态词。 */
    data class NotifState(val text: Int) : UiCommand

    /** 通知栏正文；[arg] 非空即「显示重连第 N 次」。 */
    data class NotifBody(val text: Int, val arg: Int? = null) : UiCommand

    /** 麦克风占用面板（状态条第二行 + 设置卡状态行 + 占用提示）。 */
    data class MicStrip(
        val dotTone: MicTone,
        val chatText: Int,
        val settingsText: Int,
        val holdVisible: Boolean,
        val clickable: Boolean,
        val a11yText: Int,
    ) : UiCommand

    /** 「思考中」扫光条与秒表显隐。 */
    data class ThinkingBar(val on: Boolean) : UiCommand

    /** 读屏播报（粗粒度，去重仍在 apply 侧）。 */
    data class Cue(val cue: A11yCue) : UiCommand
}

/** 连接卡正文色调：正文 / 次要正文 / 强调色（在线时与灯同色）。 */
enum class ConnTone { BODY, VARIANT, ACCENT }

/** 麦克风灯：本 App 占用 / 被其它 App 占用 / 未占用（灰色走主题 outline）。 */
enum class MicTone { SELF, OTHER, NONE }

private fun cardText(phase: ConnPhase): Int = when (phase) {
    ConnPhase.ONLINE -> R.string.set_conn_ok
    ConnPhase.CONNECTING -> R.string.set_conn_ing
    ConnPhase.OFFLINE -> R.string.set_conn_off
}

private fun cardTone(phase: ConnPhase): ConnTone = when (phase) {
    // 离线用正文色（红只留给状态点）；连接中用次要正文色（黄字对比度不足）
    ConnPhase.OFFLINE -> ConnTone.BODY
    ConnPhase.CONNECTING -> ConnTone.VARIANT
    ConnPhase.ONLINE -> ConnTone.ACCENT
}

private fun notifState(kind: ConnStatusKind, lastState: String): Int = when (kind) {
    ConnStatusKind.OFFLINE -> R.string.notify_state_offline
    ConnStatusKind.CONNECTING, ConnStatusKind.RETRYING -> R.string.notify_state_connecting
    ConnStatusKind.IDLE -> R.string.notify_state_idle
    ConnStatusKind.PAUSED -> R.string.notify_state_occupied
    ConnStatusKind.SUSPENDED -> R.string.notify_state_paused
    ConnStatusKind.TURN -> turnStateRes(lastState).takeIf { it != 0 } ?: R.string.state_idle
}

private fun notifBody(kind: ConnStatusKind): Int = when (kind) {
    ConnStatusKind.OFFLINE -> R.string.notify_text_offline
    ConnStatusKind.CONNECTING, ConnStatusKind.RETRYING -> R.string.notify_text_connecting
    ConnStatusKind.IDLE -> R.string.notify_text_idle
    ConnStatusKind.PAUSED -> R.string.notify_text_occupied
    ConnStatusKind.SUSPENDED -> R.string.notify_text_paused
    ConnStatusKind.TURN -> R.string.notify_text
}

/**
 * 连接归约器：状态快照 → 一组指令（标题 / 状态条 / 连接卡 / 通知 / 播报）。
 *
 * [micWanted] 是通话**意图**：主界面传 `micOn`，服务传 `micWanted`（切后台不清零）。
 * [micAllowed] 是「界面此刻是否允许真占麦」：主界面恒 true，服务传 `uiAllowsMic`。
 *
 * 两个消费方各自只 apply 自己那几条指令（Activity 忽略 Notif，Service 忽略 UI），
 * 因此可以共用同一个归约函数而互不产生副作用。
 */
fun reduceConn(
    conn: ConnState,
    micWanted: Boolean,
    busyOwner: String,
    lastState: String,
    micAllowed: Boolean = true,
): List<UiCommand> {
    val kind = connStatusKind(conn, micWanted, busyOwner, micAllowed)
    val dot = connPhaseColorRes(conn.phase)
    return buildList {
        add(UiCommand.Title(
            // 标题只说「知秋」：通话中由右上角挂断键表达，不再在标题里写「· 通话中」
            // （2026-11-08：同一件事说两遍多占一行，状态条才是唯一进度来源）
            label = R.string.title_chat,
            dotColorRes = dot,
            dimmed = !conn.online,
        ))
        add(UiCommand.ConnCard(cardText(conn.phase), dot, cardTone(conn.phase)))
        when (kind) {
            ConnStatusKind.OFFLINE -> add(UiCommand.Status(R.string.conn_off))
            ConnStatusKind.CONNECTING -> add(UiCommand.Status(R.string.conn_ing))
            ConnStatusKind.RETRYING -> add(UiCommand.Status(R.string.conn_retry, conn.attempt))
            ConnStatusKind.IDLE -> add(UiCommand.Status(R.string.state_idle))
            ConnStatusKind.PAUSED -> add(UiCommand.Status(R.string.state_paused))
            ConnStatusKind.SUSPENDED -> add(UiCommand.Status(R.string.state_suspended))
            ConnStatusKind.TURN -> add(UiCommand.StatusTurn)
        }
        // 重连中要说明原因；放弃重连（auth 失败会停）后更要说，否则只剩「服务已断开」
        conn.reason?.takeIf { kind == ConnStatusKind.RETRYING || kind == ConnStatusKind.OFFLINE }?.let {
            add(UiCommand.StatusReason(reasonTextRes(it)))
        }
        add(UiCommand.NotifState(notifState(kind, lastState)))
        add(UiCommand.NotifBody(
            text = if (conn.retrying) R.string.notify_text_retry else notifBody(kind),
            arg = if (conn.retrying) conn.attempt else null,
        ))
        add(UiCommand.Cue(a11yCue(kind, lastState)))
    }
}

/**
 * 通话归约器：麦克风占用面板 + 思考条显隐。
 *
 * 标题恒为「知秋」（通话态由右上角挂断键表达），由 [reduceConn] 统一给出；
 * 暂停/挂断的文案差异由 [connStatusKind] 的 PAUSED/SUSPENDED/IDLE 分支给出。
 */
fun reduceCall(
    micOn: Boolean,
    busyOwner: String,
    lastState: String,
    onChatPage: Boolean,
): List<UiCommand> = listOf(
    UiCommand.MicStrip(
        dotTone = when (busyOwner) {
            "self" -> MicTone.SELF
            "other" -> MicTone.OTHER
            else -> MicTone.NONE
        },
        chatText = when (busyOwner) {
            "self" -> R.string.busy_self
            "other" -> R.string.busy_other
            else -> R.string.busy_none
        },
        settingsText = when (busyOwner) {
            "self" -> R.string.set_busy_self
            "other" -> R.string.set_busy_other
            else -> R.string.set_busy_none
        },
        holdVisible = busyOwner == "other" && onChatPage,
        clickable = busyOwner == "other",
        a11yText = if (busyOwner == "other") R.string.a11y_busy_restore else R.string.a11y_busy,
    ),
    // 挂断后服务端仍可能推 thinking：必须同时要求「在通话 + 没被别的 App 占麦」
    UiCommand.ThinkingBar(on = lastState == "thinking" && micOn && busyOwner != "other"),
)

/** 取指定类型的指令；归约器保证每种表面至多一条。 */
inline fun <reified T : UiCommand> List<UiCommand>.cmd(): T? =
    firstOrNull { it is T } as? T
