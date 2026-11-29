package com.zhiqiu.voice.domain.call

/** 麦克风闸门结论：该不该真占话筒。 */
enum class MicGateResult { ON, OFF, PAUSED }

/** 原因码：只进决策日志/排障，不新增用户文案。 */
enum class MicGateReason {
    CALL_ON,      // 想通话 + 界面允许 + 焦点在手
    NO_CALL,      // 用户没要通话
    UI_OFF,       // 页面离屏 / 不在对话页设置页 / App 不在前台
    FOCUS_LOST,   // 音频焦点在别人手里
    OCCUPIED,     // 已被其他应用占用（仅用于区分原因）
    ;

    /** 决策日志用的一句话（线上文案在 strings.xml，别拿这里当 UI 文案）。 */
    fun label(): String = when (this) {
        CALL_ON -> "通话中"
        NO_CALL -> "没在通话"
        UI_OFF -> "页面离屏/不在前台"
        FOCUS_LOST -> "焦点丢失"
        OCCUPIED -> "被占用"
    }
}

/** 判定结果 + 原因（原因只用于日志，不参与分支）。 */
data class MicGate(val result: MicGateResult, val reason: MicGateReason) {
    val on: Boolean get() = result == MicGateResult.ON
}

/**
 * 麦克风闸门**唯一判定**（纯函数，可 JVM 测）：Activity 的「页面/前台」与 Service 的
 * 「焦点/占用」原来各自写一套恢复条件，这里合一处。
 *
 * 顺序即优先级：
 * 1. 用户没想通话 → OFF；
 * 2. 界面收回授权（离屏/切到会话日志页/后台）→ OFF —— 这是硬闸，焦点回来也不许偷偷开；
 * 3. 想通话但焦点被抢 → PAUSED（暂停，不是挂断；焦点回来可恢复）；
 * 4. 其余 → ON。
 *
 * [busyOwner] **只用来区分原因**（被占用 vs 单纯焦点丢失），不改变结论：
 * 焦点回来那一刻 `busyOwner` 可能还是 `other`（占用状态没来得及刷新），
 * 拿它阻断会让「来电结束自动恢复」失效。
 */
fun shouldMicOn(
    uiAllows: Boolean,
    focusHeld: Boolean,
    busyOwner: String,
    callOn: Boolean,
): MicGate = when {
    !callOn -> MicGate(MicGateResult.OFF, MicGateReason.NO_CALL)
    !uiAllows -> MicGate(MicGateResult.OFF, MicGateReason.UI_OFF)
    !focusHeld -> MicGate(
        MicGateResult.PAUSED,
        if (busyOwner == "other") MicGateReason.OCCUPIED else MicGateReason.FOCUS_LOST,
    )
    else -> MicGate(MicGateResult.ON, MicGateReason.CALL_ON)
}
