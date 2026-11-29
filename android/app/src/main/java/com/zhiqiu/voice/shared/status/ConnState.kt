package com.zhiqiu.voice.shared.status

import com.zhiqiu.voice.R

/** 连接相位：离线 / 连接中（含重连等待）/ 在线。 */
enum class ConnPhase { OFFLINE, CONNECTING, ONLINE }

/**
 * 连接状态机（纯逻辑，可 JVM 测）。
 *
 * 这是主界面/状态条/通知栏共用的**唯一连接真源**：
 * - [ConnPhase.OFFLINE]：未连接
 * - [ConnPhase.CONNECTING]：已发起建链，握手/ready 还没完成
 * - [ConnPhase.ONLINE]：服务端 `ready` 已确认
 *
 * [attempt]：0 = 首次连接；>0 = 第 N 次自动重连（指数退避期间保持）。
 */
data class ConnState(
    val phase: ConnPhase = ConnPhase.OFFLINE,
    val attempt: Int = 0,
    /** 最近一次断线原因；重连期间保留，连上即清空。 */
    val reason: DisconnectReason? = null,
) {
    val online: Boolean get() = phase == ConnPhase.ONLINE

    /** 正在自动重连（既有重试次数，也有等待/建链过程）。 */
    val retrying: Boolean get() = phase == ConnPhase.CONNECTING && attempt > 0

    /** 「断开」按钮何时有意义：在线（真断）或连接中（停止重连）。 */
    val canStop: Boolean get() = phase == ConnPhase.ONLINE || phase == ConnPhase.CONNECTING

    fun connecting(attempt: Int = 0) = ConnState(ConnPhase.CONNECTING, attempt.coerceAtLeast(0), reason)

    /** `ready` 成功后才算在线；断链时保留 attempt，交给下一次 [connecting] 覆盖。 */
    fun connected(ok: Boolean, reason: DisconnectReason? = null) =
        if (ok) ConnState(ConnPhase.ONLINE, 0)
        else ConnState(ConnPhase.OFFLINE, attempt, reason)
}

/**
 * 状态文案类别（具体资源在 UI 层映射，判断逻辑本身可测）。
 *
 * 主界面状态条、通知栏标题、通知栏操作**全部**由 [connStatusKind] 派生：
 * 同一个「连接 + 通话意图 + 占用 + 是否允许占麦」组合，三处不许各写一套。
 */
enum class ConnStatusKind { OFFLINE, CONNECTING, RETRYING, IDLE, PAUSED, SUSPENDED, TURN }

/**
 * @param micOn 用户**通话意图**（挂在就 true，切后台不会改）
 * @param micAllowed 界面是否允许真占话筒（前台且在对话页/设置页）
 *
 * 判定顺序即语义优先级：
 * 1. 没连接/在连接：先讲连接，别报通话态；
 * 2. 不想通话：就是「待机」——**与前台/后台无关**（挂断后切后台不该被说成「已闭麦」）；
 * 3. 想通话但界面让出话筒：`SUSPENDED`（切后台/离屏，通话未挂断）；
 * 4. 想通话且被别的应用占着：`PAUSED`；
 * 5. 其余才是轮次态。
 */
fun connStatusKind(
    state: ConnState,
    micOn: Boolean,
    busyOwner: String,
    micAllowed: Boolean = true,
): ConnStatusKind = when {
    state.phase == ConnPhase.OFFLINE -> ConnStatusKind.OFFLINE
    state.phase == ConnPhase.CONNECTING ->
        if (state.retrying) ConnStatusKind.RETRYING else ConnStatusKind.CONNECTING
    !micOn -> ConnStatusKind.IDLE
    !micAllowed -> ConnStatusKind.SUSPENDED
    busyOwner == "other" -> ConnStatusKind.PAUSED
    else -> ConnStatusKind.TURN
}

/** 读屏该播哪一句（纯判断，文案在 UI 层映射）。[NONE] = 这个状态不值得打断用户。 */
enum class A11yCue { NONE, OFFLINE, CONNECTING, PAUSED, LISTENING, SPEAKING }

/**
 * 读屏播报：**只播粗粒度变化**（离线/连接中/聆听/说话/暂停），
 * 思考、转写这类高频状态一律不播（否则读屏一秒一句，比不播更烦）。
 */
fun a11yCue(kind: ConnStatusKind, lastState: String): A11yCue = when (kind) {
    ConnStatusKind.OFFLINE -> A11yCue.OFFLINE
    ConnStatusKind.CONNECTING, ConnStatusKind.RETRYING -> A11yCue.CONNECTING
    ConnStatusKind.PAUSED, ConnStatusKind.SUSPENDED -> A11yCue.PAUSED
    ConnStatusKind.TURN -> when (lastState) {
        "listening" -> A11yCue.LISTENING
        "speaking" -> A11yCue.SPEAKING
        else -> A11yCue.NONE
    }
    // 待机不播：接上服务但没通话、挂断本身由 [MainActivity.endCallUi] 单独播一句，
    // 否则「离线→在线待机」会被误播成「已挂断」。
    ConnStatusKind.IDLE -> A11yCue.NONE
}

/**
 * 服务端轮次状态 → 文案资源（主界面状态条与通知栏共用同一张表）。
 * 表里没有的值返回 0，由调用方决定怎么兜底（主界面原样显示，通知栏用 `state_idle`）。
 */
fun turnStateRes(v: String): Int = when (v) {
    "listening" -> R.string.state_listening
    "transcribing" -> R.string.state_transcribing
    "thinking" -> R.string.state_thinking
    "speaking" -> R.string.state_speaking
    "idle" -> R.string.state_idle
    else -> 0
}

/**
 * 连接相位 → 状态灯色（顶栏小点与设置卡共用**同一张表**）。
 *
 * 相位为空（快照缺字段等防御场景）一律按离线，保证灯色永远有确定值。
 */
fun connPhaseColorRes(phase: ConnPhase?): Int = when (phase) {
    ConnPhase.ONLINE -> R.color.state_ok
    ConnPhase.CONNECTING -> R.color.dot_transcribing
    ConnPhase.OFFLINE, null -> R.color.state_err
}
