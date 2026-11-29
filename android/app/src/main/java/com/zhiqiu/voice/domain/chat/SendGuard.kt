package com.zhiqiu.voice.domain.chat

/**
 * 发送前置判定（纯 Kotlin，无 Android 依赖，JVM 可测）。
 *
 * 为什么单独抽：`sendTyped` 里「空 → 静默、未连接/没引擎 → 提示、否则放行」原本
 * 与 View 读写、引擎调用混在一个方法里，判定顺序（**先判空再判连接**）只能靠读代码维持。
 * 这里只出决策，文案与真正发送仍在表现层。
 */

/** 发送被拒的原因；具体文案由表现层映射（domain 不许引用 `R`）。 */
enum class SendRejectReason {
    /** 未连接或没有引擎：需要先连上服务。 */
    NEED_CONNECTION,
}

sealed interface SendDecision {
    /** 放行；[text] 已 trim，可直接发给引擎并落库。 */
    data class Send(val text: String) : SendDecision

    /** 空文本（含纯空白）：不发，也不提示。 */
    data object Ignore : SendDecision

    /** 未连接或没有引擎：[reason] 由表现层翻成给用户的唯一反馈。 */
    data class Reject(val reason: SendRejectReason) : SendDecision
}

/**
 * 文本发送的前置判定。
 *
 * 顺序即现状：先 trim 判空（空文本离线时也**不弹** toast），再判「已连接 + 有引擎」。
 */
fun sendGuard(rawText: String, connected: Boolean, hasEngine: Boolean): SendDecision {
    val text = rawText.trim()
    if (text.isEmpty()) return SendDecision.Ignore
    if (!connected || !hasEngine) return SendDecision.Reject(SendRejectReason.NEED_CONNECTION)
    return SendDecision.Send(text)
}

