package com.zhiqiu.voice.common.streaming

/**
 * 流式帧调度决策（纯 Kotlin，无 Android 依赖，JVM 可测）。
 *
 * 为什么单独抽：MainActivity 里「这一片现在画 / 等多久再画 / 什么都不做」和
 * 「收尾时尾巴吐完还是丢弃」原本是散在调用点的 if，判断与 View 操作混在一起，
 * 真机上无法回归。这里只留决策，定时器与绘制仍在 Activity 侧。
 *
 * 契约与搬码前逐字等价（见 StreamFramePolicyTest）：
 *  1. [StreamThrottle.push] 返回非空 → 立刻画；
 *  2. 返回 null → 安排一次延时 flush，延时至少 1ms（不空转重排）；
 *  3. [StreamThrottle.flush] 返回 null/空串 → 不吐空帧；
 *  4. 收尾时归属会话仍是当前会话才吐尾巴，否则整帧丢弃（绝不跨会话吐字）。
 */
sealed interface FrameAction {
    /** 现在画这段（已含之前攒下的字）。 */
    data class Draw(val text: String) : FrameAction

    /** 未到帧点：按 [delayMs] 安排一次定时 flush。 */
    data class Wait(val delayMs: Long) : FrameAction

    /** 没有可画内容，什么都不做。 */
    data object Idle : FrameAction
}

/** 收尾（挂断 / 断链 / 切会话）时，攒着的尾巴该怎么处理。 */
enum class StreamDisposition {
    /** 归属会话仍是当前会话：先把尾帧吐完再定稿，不丢字。 */
    FLUSH,

    /** 已切走或本轮归属作废：整帧丢弃。 */
    DROP,
}

/**
 * [StreamThrottle.push] 之后的决策。
 *
 * @param chunk push 的返回值：非空即这一片已经到帧点。
 * @param pendingDelayMs [StreamThrottle.delayMs] 的读数（无待吐内容时为 0）。
 */
fun frameAfterPush(chunk: String?, pendingDelayMs: Long): FrameAction =
    if (chunk != null) FrameAction.Draw(chunk)
    else FrameAction.Wait(pendingDelayMs.coerceAtLeast(1L))

/** [StreamThrottle.flush] 之后的决策（定时器到点与收尾共用）。 */
fun frameAfterFlush(tail: String?): FrameAction =
    if (tail.isNullOrEmpty()) FrameAction.Idle else FrameAction.Draw(tail)

/** 收尾时的归属判定：只有归属会话仍是当前会话才允许吐尾巴。 */
fun streamDisposition(streamConvId: String?, activeConvId: String): StreamDisposition =
    if (streamConvId != null && streamConvId == activeConvId) StreamDisposition.FLUSH
    else StreamDisposition.DROP
