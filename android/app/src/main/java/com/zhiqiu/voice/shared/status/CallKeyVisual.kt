package com.zhiqiu.voice.shared.status

import com.zhiqiu.voice.R

/** 通话键三态：未通话 / 建链中 / 通话中。 */
enum class CallKeyState { IDLE, CONNECTING, IN_CALL }

/**
 * 标题栏通话键外观（纯 Kotlin，无 Android / Material 依赖；只引用资源 id 常量，JVM 可测）。
 *
 * 为什么单独抽：三态的判定与「压暗多少 / 读屏怎么说」若和 View 赋值混排，
 * 每次换控件都要重写一遍，改错一次就是通话入口回归。
 *
 * 状态来源只有两份既有状态：通话意图 `micOn` 与连接相位 `ConnPhase`，**不另存一份 UI 状态**。
 * 优先级（别顺手调）：
 *  1. 通话中 > 建链中：断线重连期间挂断入口必须常驻，否则用户被卡在「打不通也挂不掉」；
 *  2. 建链中 > 未通话：建链期间给「进行中」指示，而不是可重复点的听筒；
 *  3. 永不禁用：离线也要能点，点一下由 toast 给反馈（禁用＝点了没反应）。
 */
data class CallKeyVisual(
    val state: CallKeyState,
    val contentDescriptionRes: Int,
    val enabled: Boolean = true,
)

/** 三态裁决：micOn / connected 来自宿主既有字段，connecting = 连接相位为 CONNECTING。 */
fun callKeyVisual(micOn: Boolean, connected: Boolean, connecting: Boolean): CallKeyVisual = when {
    micOn -> CallKeyVisual(CallKeyState.IN_CALL, R.string.cd_call_on)
    connecting -> CallKeyVisual(CallKeyState.CONNECTING, R.string.cd_call_connecting)
    !connected -> CallKeyVisual(CallKeyState.IDLE, R.string.cd_call_offline)
    else -> CallKeyVisual(CallKeyState.IDLE, R.string.cd_call_off)
}
