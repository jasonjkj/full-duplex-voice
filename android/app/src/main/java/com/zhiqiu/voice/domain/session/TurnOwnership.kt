package com.zhiqiu.voice.domain.session

import com.zhiqiu.voice.domain.chat.ChatSnapshot
import com.zhiqiu.voice.domain.chat.ChatStep

/**
 * 轮次归属状态（唯一所有者）：回答属于哪条会话、用户发言属于哪条会话、在途回答累计了多少。
 *
 * 为什么单列：这五个字段决定「切会话会不会串字/丢尾帧」，是聊天域最敏感的语义。
 * 以前散在 `MainActivity` 里，任何一段代码都能改；现在只有本对象能改，且 `applyStep`
 * 是 [com.zhiqiu.voice.domain.chat.reduceChat] 返回结果的**唯一**落点，顺序与旧实现一致。
 *
 * 线程模型（沿用现状）：只在主线程读写。
 */
class TurnOwnership {
    /** 本轮回答归属（用户开口/发文本时捕获）；完成时绝不回读 active()。 */
    var turnConvId: String? = null

    /** 用户发言归属（开口那一刻捕获）；字幕定稿/回声写回它。 */
    var pendingConvId: String? = null

    /** 本地刚发了文本，等 transcript 回填；值是归属会话 id。 */
    var pendingLocalConvId: String? = null

    /** 在途回答归属（按 turnConvId）：切走再切回能接上。 */
    var streamConvId: String? = null

    /** 在途回答已收到的全文（按 [streamConvId] 归属）。 */
    val streamText = StringBuilder()

    /** 给聊天判定用的快照（只读；不改自身）。 */
    fun snapshot(activeId: String, hasPartialUser: Boolean): ChatSnapshot = ChatSnapshot(
        activeId = activeId,
        turnConvId = turnConvId,
        pendingConvId = pendingConvId,
        pendingLocalConvId = pendingLocalConvId,
        streamConvId = streamConvId,
        streamTextEmpty = streamText.isEmpty(),
        hasPartialUser = hasPartialUser,
    )

    /**
     * 把判定结果原样落回自身：归属字段按 step 覆盖，
     * `resetStreamText` 先清空再 `appendStreamText`（与旧 `applyChatStep` 的顺序一致）。
     */
    fun applyStep(step: ChatStep) {
        turnConvId = step.turnConvId
        pendingConvId = step.pendingConvId
        pendingLocalConvId = step.pendingLocalConvId
        streamConvId = step.streamConvId
        if (step.resetStreamText) streamText.setLength(0)
        step.appendStreamText?.let { streamText.append(it) }
    }

    /** 挂断：待回填/在途归属作废，但本轮回答归属留给服务端 Done 收尾（与旧实现一致）。 */
    fun clearPendingAndStream() {
        pendingConvId = null
        pendingLocalConvId = null
        streamConvId = null
        streamText.setLength(0)
    }

    /** 挂断/断链：在途轮次一律作废，别再写回任何会话。 */
    fun reset() {
        turnConvId = null
        pendingConvId = null
        pendingLocalConvId = null
        streamConvId = null
        streamText.setLength(0)
    }
}
