package com.zhiqiu.voice.domain.session

/**
 * 切会话恢复判定（纯 Kotlin，JVM 可测）。
 *
 * 从 `ChatRenderReduce.kt` 拆出：它描述的是「切回会话时该接哪些状态」，
 * 属于会话域，不属于聊天渲染域。
 */
data class RestoreSnapshot(
    val activeId: String,
    val messageCount: Int,
    val streamConvId: String?,
    val streamTextEmpty: Boolean,
    val lastState: String,
    val micOn: Boolean,
    val turnConvId: String?,
    val pendingConvId: String?,
)

data class RestoreStep(
    /** 切回「正在出答案」的那条会话：把已收到的半截接回去。 */
    val replayStreamText: Boolean,
    /** 正在想且这是本轮归属：把三点补回来（State 事件不会为切回来再补发一次）。 */
    val showTyping: Boolean,
    /** 空会话（含草稿）只显示空态，不渲染任何历史。 */
    val emptyVisible: Boolean,
)

fun reduceRestore(snap: RestoreSnapshot): RestoreStep {
    val replay = snap.streamConvId != null &&
        snap.streamConvId == snap.activeId &&
        !snap.streamTextEmpty
    val owner = snap.turnConvId ?: snap.pendingConvId
    val typing = !replay &&
        snap.lastState == "thinking" &&
        snap.micOn &&
        (owner == null || owner == snap.activeId)
    return RestoreStep(
        replayStreamText = replay,
        showTyping = typing,
        emptyVisible = snap.messageCount == 0,
    )
}
