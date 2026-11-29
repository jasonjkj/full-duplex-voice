package com.zhiqiu.voice.domain.call

/**
 * 通话展示与接通判定（纯规则，可 JVM 测）。
 *
 * 只做**判定**，不碰控件/服务：结论由界面映射成图标、文案与动作。
 * 与 [MicGate] 的分工：那个回答「现在能不能真收音」，这里回答「界面该摆哪一种外观」。
 */

/** 通话键点一下该做什么：离线先提示、通话中挂断、未通话接通。 */
enum class MicTap { OFFLINE, HANGUP, CALL }

fun micTap(connected: Boolean, micOn: Boolean): MicTap = when {
    !connected -> MicTap.OFFLINE
    micOn -> MicTap.HANGUP
    else -> MicTap.CALL
}

/**
 * 「打断」键可见：要同时在线、在通话、没被别的 App 占麦，且服务端确实在**说或想**。
 * 思考期没有声音，但在途 LLM 轮可以被取消（2026-11-12 主人实测要求「思考时也要能打断」）；
 * 挂断后服务端可能还在途推 speaking/thinking —— 这类一律不摆打断。
 */
fun bargeVisible(connected: Boolean, micOn: Boolean, busyOwner: String, lastState: String): Boolean =
    connected && micOn && busyOwner != "other" && (lastState == "speaking" || lastState == "thinking")

/**
 * 顶部涟漪带：只说「本机此刻在放知秋的声音」。
 * 不看连接：断链后没有音频进来，状态自然会离开 speaking。
 */
fun rippleActive(micOn: Boolean, busyOwner: String, lastState: String): Boolean =
    micOn && busyOwner != "other" && lastState == "speaking"

/**
 * 后台继续通话：只有「已接通 + 开了后台通话 + 当前页允许占麦」才在离开界面后保留麦克风。
 * 锁屏与切到别的 App 同一语义（2026-11-08 起不再区分屏幕是否亮着）；
 * 开关关掉、或当前页本身不许占麦时一律撤麦。
 */
fun keepsMicInBackground(
    micOn: Boolean,
    backgroundCall: Boolean,
    pageAllowsMic: Boolean,
): Boolean = micOn && backgroundCall && pageAllowsMic

/**
 * 熄屏保留麦克风：只用于「用户按电源键熄屏」这一条路径（切走别的 App 仍走
 * [keepsMicInBackground]）。与豆包/元宝对齐：屏幕黑了也能接着聊，不必点亮屏幕。
 */
fun keepsMicOnScreenOff(
    micOn: Boolean,
    screenOffCall: Boolean,
    pageAllowsMic: Boolean,
): Boolean = micOn && screenOffCall && pageAllowsMic

/**
 * 通话中屏幕常亮：四个条件缺一不可——已接通、**当前页是对话页**、App 在前台、开关开着。
 * 注意这里不用 `pageAllowsMic`：设置页也允许占麦，但离开对话页就该恢复系统休眠。
 * 只在 Activity 上作用（`FLAG_KEEP_SCREEN_ON`），Activity 不可见时由系统自动失效。
 */
fun keepsScreenOn(
    micOn: Boolean,
    onChatPage: Boolean,
    foreground: Boolean,
    prefOn: Boolean,
): Boolean = micOn && onChatPage && foreground && prefOn

/** 被占麦后是否值得给出「恢复」入口：只在真被别的 App 占着时。 */
fun canRestoreMic(connected: Boolean, busyOwner: String): Boolean =
    connected && busyOwner == "other"

/**
 * 挂断对麦克风意图的裁决：**用户挂断与引擎自挂断必须走同一条**，一律清零。
 * 若改成「保留原值」，服务端/引擎主动挂断后旋转重建会经快照把麦还原成开（自动重开麦，
 * 2026-11-05 实测真 bug）。
 */
fun micIntentAfterHangup(): Boolean = false
