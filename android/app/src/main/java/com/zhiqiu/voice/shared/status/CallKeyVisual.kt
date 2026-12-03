package com.zhiqiu.voice.shared.status

import com.zhiqiu.voice.R

/** 通话键四态：未通话 / 建链中 / 通话中 / 通话已暂停（让出了麦克风）。 */
enum class CallKeyState { IDLE, CONNECTING, IN_CALL, SUSPENDED }

/**
 * 标题栏通话键外观（纯 Kotlin，无 Android / Material 依赖；只引用资源 id 常量，JVM 可测）。
 *
 * 为什么单独抽：三态的判定与「压暗多少 / 读屏怎么说」若和 View 赋值混排，
 * 每次换控件都要重写一遍，改错一次就是通话入口回归。
 *
 * 状态来源只有两份既有状态：通话意图 `micOn` 与连接相位 `ConnPhase`，**不另存一份 UI 状态**。
 * 优先级（别顺手调）：
 *  1. 通话已暂停 > 通话中 > 建链中：暂停时仍是一通未挂断的电话，必须能挂断；
 *     外观与通话中一致（红实心挂断），「已让出麦克风」由状态条文案表达
 *     （2026-12-02 现场反馈：描边外观在会话/日志页看起来像没接通）；
 *  2. 通话中 > 建链中：断线重连期间挂断入口必须常驻，否则用户被卡在「打不通也挂不掉」；
 *  3. 建链中 > 未通话：建链期间给「进行中」指示，而不是可重复点的听筒；
 *  4. 永不禁用：离线也要能点，点一下由 toast 给反馈（禁用＝点了没反应）。
 */
data class CallKeyVisual(
    val state: CallKeyState,
    val contentDescriptionRes: Int,
    val enabled: Boolean = true,
)

/**
 * 四态裁决：micOn / connected 来自宿主既有字段，connecting = 连接相位为 CONNECTING，
 * micAllowed = 当前页/前台是否允许真占麦（与 [shouldMicOn] 同一口径的界面侧输入）。
 *
 * 「想通话但界面让出话筒」= 暂停，不是挂断：通话键必须还能挂断，但外观不能再说「正在通话」。
 */
fun callKeyVisual(
    micOn: Boolean,
    connected: Boolean,
    connecting: Boolean,
    micAllowed: Boolean = true,
): CallKeyVisual = when {
    micOn && !micAllowed -> CallKeyVisual(CallKeyState.SUSPENDED, R.string.cd_call_suspended)
    micOn -> CallKeyVisual(CallKeyState.IN_CALL, R.string.cd_call_on)
    connecting -> CallKeyVisual(CallKeyState.CONNECTING, R.string.cd_call_connecting)
    !connected -> CallKeyVisual(CallKeyState.IDLE, R.string.cd_call_offline)
    else -> CallKeyVisual(CallKeyState.IDLE, R.string.cd_call_off)
}
