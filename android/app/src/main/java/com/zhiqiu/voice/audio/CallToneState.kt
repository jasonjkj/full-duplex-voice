package com.zhiqiu.voice.audio

/**
 * 通话提示音的状态判据（纯逻辑，方便 JVM 单测）。
 *
 * - 只有**真的接通过**才响「挂断」音；从没接通（焦点被拒打不出去）不补一声。
 * - 一次通话只响一次「接通」音（切页/焦点恢复的重复开麦不再响）。
 * - **引擎侧挂断**（麦克风启动失败、服务端要求结束等）必须静默清零：
 *   它可能发生在一轮通话中的任何时刻，之后既不能补挂断音，也不能把状态卡在「已建立」。
 *
 * 为什么不能用「用户想开麦」(micWanted) 代替：setMic(true) 是先写意图、再申请焦点，
 * 焦点申请失败只记日志、不挂断（2026-11-08 D11），此刻意图已经是 true ——
 * 拿它判定会把「从没接通」误认成「接通过」。
 */
class CallToneState {

    var established = false
        private set

    /** 开始收麦：返回 true 表示该响「接通」音（已建立过就不重复响）。 */
    fun onMicStart(): Boolean {
        if (established) return false
        established = true
        return true
    }

    /** 用户/焦点导致的挂断：返回 true 表示该响「挂断」音。 */
    fun onHangup(): Boolean {
        if (!established) return false
        established = false
        return true
    }

    /** 引擎自己挂断：静默清零，不响任何提示音。 */
    fun onEngineHangup() {
        established = false
    }
}
