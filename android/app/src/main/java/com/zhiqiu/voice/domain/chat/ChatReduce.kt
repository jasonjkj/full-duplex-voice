package com.zhiqiu.voice.domain.chat

import com.zhiqiu.voice.data.ROLE_ASSISTANT
import com.zhiqiu.voice.data.ROLE_USER

/**
 * 消息流渲染判定（纯 Kotlin，无 View / Context / 协程，JVM 可测）。
 *
 * 从 `MainActivity.render()` 的 `State / AiDelta / AiDone` 与 `onTranscript` 逐条搬出，
 * **初始落地是零行为变化的现状等价**（2026-11-04）：归属谁、什么时候画 typing / partial、
 * 切会话时只存不画，全部按搬码前的分支照抄。发现可疑点只记录，不在这个文件里改行为。
 *
 * 三层分工：
 *  1. 本文件只产出**指令 + 下一份归属快照**，不碰 adapter、不碰 store；
 *  2. `MainActivity.applyChatStep` 按指令顺序执行副作用；
 *  3. 调度（StreamThrottle 的帧合流）留在 Activity，后续 R2 再搬。
 */

/** 消息流事件：与 `VoiceEngine.Ui` 解耦，只保留渲染判定需要的信息。 */
sealed interface ChatEvent {
    /** 服务端状态机值（thinking / speaking / listening / idle）。 */
    data class State(val state: String) : ChatEvent

    /** 流式增量。 */
    data class Delta(val text: String) : ChatEvent

    /** 本轮定稿（服务端全文）。`displayText` 只用于屏幕排版，落库仍用 `text`。 */
    data class Done(val text: String, val displayText: String? = null) : ChatEvent

    /** 用户字幕；`final=false` 为边说边出的未定稿。 */
    data class Transcript(val text: String, val final: Boolean) : ChatEvent

    /**
     * 服务端判定的打断（barge-in）。
     *
     * [speaking]：打断发生在「出声期」还是「思考期」。出声期没有在途流时，被打断的是
     * 最后一条已定稿回答；思考期没有任何内容说出口，不能给上一条回答挂「已打断」。
     */
    data class Interrupt(val speaking: Boolean) : ChatEvent
}

/**
 * 判定输入快照。归属字段全部来自 Activity；`hasPartialUser` 只暴露「有没有未定稿气泡」，
 * 不暴露 Msg 本身（状态仍由 Activity + adapter 持有）。
 */
data class ChatSnapshot(
    val activeId: String,
    val turnConvId: String? = null,
    val pendingConvId: String? = null,
    val pendingLocalConvId: String? = null,
    val streamConvId: String? = null,
    val streamTextEmpty: Boolean = true,
    val hasPartialUser: Boolean = false,
)

/** 渲染指令：全部是数据，Activity 按顺序 apply。 */
sealed interface ChatAction {
    data object ShowTyping : ChatAction
    data object HideTyping : ChatAction
    data object DropPartialUser : ChatAction
    data class CommitPartialUser(val text: String) : ChatAction
    data class ShowPartialUser(val text: String) : ChatAction
    data class AddUserBubble(val text: String) : ChatAction
    data class ReplaceLastUserBubble(val text: String) : ChatAction
    data class PushDelta(val text: String) : ChatAction
    data object FlushFrame : ChatAction
    data object DropFrame : ChatAction
    data class FinalizeStream(val text: String?) : ChatAction

    /** 打断标记；[canMarkLast] 见 [ChatEvent.Interrupt.speaking]。 */
    data class MarkInterrupted(val canMarkLast: Boolean) : ChatAction

    /** 打断收尾：旧气泡按当前内容封口，后续回答另起一条。 */
    data object EndStream : ChatAction
    data class PersistAppend(val convId: String, val role: String, val text: String) : ChatAction
    data class PersistReplaceLastUser(val convId: String, val text: String) : ChatAction
    data object RefreshEmpty : ChatAction
    data class Scroll(val force: Boolean = false) : ChatAction
}

/** 判定结果：要执行的指令 + 判定后的归属快照（Activity 原样回写自己的字段）。 */
data class ChatStep(
    val actions: List<ChatAction>,
    val turnConvId: String?,
    val pendingConvId: String?,
    val pendingLocalConvId: String?,
    val streamConvId: String?,
    val resetStreamText: Boolean = false,
    val appendStreamText: String? = null,
)

/**
 * 一次事件的渲染判定。
 *
 * 归属纪律（搬码前既有语义，不得顺手改）：
 *  - 回答只写回发起该轮的会话（`turnConvId`），完成时**绝不**回读 `active()`；
 *  - 用户字幕归属在开口那一刻捕获（`pendingConvId`），切走后定稿仍写回原会话；
 *  - 在途回答切走后**只累积 `streamText` 不画**，切回来再接上。
 */
fun reduceChat(event: ChatEvent, snap: ChatSnapshot, log: (String) -> Unit = {}): ChatStep {
    val step = when (event) {
        is ChatEvent.State -> reduceState(event.state, snap)
        is ChatEvent.Delta -> reduceDelta(event.text, snap)
        is ChatEvent.Done -> reduceDone(event.text, event.displayText, snap)
        is ChatEvent.Transcript -> reduceTranscript(event.text, event.final, snap)
        is ChatEvent.Interrupt -> reduceInterrupt(event.speaking, snap)
    }
    logDecision(event, snap, step, log)
    return step
}

private fun reduceState(state: String, s: ChatSnapshot): ChatStep {
    val owner = s.turnConvId ?: s.pendingConvId
    // 本轮属于别的会话时不许挂三点：切走后新会话不得出现幽灵三点
    val show = state == "thinking" && (owner == null || owner == s.activeId)
    val actions = if (show) {
        listOf(ChatAction.ShowTyping, ChatAction.RefreshEmpty, ChatAction.Scroll())
    } else {
        listOf(ChatAction.HideTyping, ChatAction.RefreshEmpty)
    }
    return ChatStep(actions, s.turnConvId, s.pendingConvId, s.pendingLocalConvId, s.streamConvId)
}

private fun reduceDelta(text: String, s: ChatSnapshot): ChatStep {
    // 万一漏了归属（服务端主动开口）才取当前会话
    val owner = s.turnConvId ?: s.activeId
    val reset = s.streamConvId != owner
    val visible = s.activeId == owner
    val actions = if (visible) {
        // 当前会话可见：边收边画；切走的那一半走 else，只存不画
        listOf(ChatAction.HideTyping, ChatAction.PushDelta(text))
    } else {
        emptyList()
    }
    // 不管可不可见都累积全文：切走再切回能接着画，不会只剩后半截
    return ChatStep(actions, owner, s.pendingConvId, s.pendingLocalConvId, owner, reset, text)
}

private fun reduceDone(text: String, displayText: String?, s: ChatSnapshot): ChatStep {
    val owner = s.turnConvId ?: s.activeId
    val visible = s.activeId == owner
    val actions = mutableListOf<ChatAction>()
    if (visible) {
        actions += ChatAction.HideTyping
        // turn 结束必须 flush：尾巴没吐完就定稿会少字
        actions += ChatAction.FlushFrame
        // 气泡按折行后的展示文本定稿；台账仍存原文，避免 `\n\n` 混进历史
        actions += ChatAction.FinalizeStream(displayText?.ifBlank { null } ?: text.ifBlank { null })
    } else {
        actions += ChatAction.DropFrame
    }
    if (text.isNotBlank()) actions += ChatAction.PersistAppend(owner, ROLE_ASSISTANT, text)
    actions += ChatAction.RefreshEmpty
    actions += ChatAction.Scroll()
    return ChatStep(actions, null, s.pendingConvId, s.pendingLocalConvId, null, resetStreamText = true)
}

/**
 * 打断：本轮作废，旧气泡封口。
 *
 * 两个必须一起做（2026-11-12 实测）：
 *  - 只打「已打断」标记、不封口 → 下一轮回答继续追加进这条旧气泡；
 *  - 不清理 `streamConvId/streamText` → 切会话再回来会把两轮文字接成一整段。
 *
 * `turnConvId` 改挂到 `pendingConvId`：旧轮已死，但打断它的这一轮（打字已发出 / 语音正在收音）
 * 必须有归属，否则后续 delta 会回落 `active()` —— 切走会话时把回答写进别的会话。
 */
private fun reduceInterrupt(speaking: Boolean, s: ChatSnapshot): ChatStep {
    val actions = listOf(
        ChatAction.MarkInterrupted(canMarkLast = speaking),
        ChatAction.EndStream,
    )
    return ChatStep(
        actions = actions,
        turnConvId = s.pendingConvId,
        pendingConvId = s.pendingConvId,
        pendingLocalConvId = s.pendingLocalConvId,
        streamConvId = null,
        resetStreamText = true,
    )
}

private fun reduceTranscript(text: String, final: Boolean, s: ChatSnapshot): ChatStep {
    if (!final) {
        val owner = s.pendingConvId ?: s.activeId
        val actions = if (s.activeId == owner) {
            listOf(ChatAction.ShowPartialUser(text), ChatAction.RefreshEmpty, ChatAction.Scroll())
        } else {
            emptyList()
        }
        return ChatStep(actions, s.turnConvId, owner, s.pendingLocalConvId, s.streamConvId)
    }

    val owner = s.pendingConvId ?: s.activeId
    val localEcho = s.pendingLocalConvId
    val visible = s.activeId == owner
    val cleared = ChatStep(
        actions = emptyList(),
        turnConvId = s.turnConvId,
        pendingConvId = null,
        pendingLocalConvId = null,
        streamConvId = s.streamConvId,
    )

    // 空的定稿 = 这句作废（咳嗽），撤掉未定稿气泡；不建轮次
    if (text.isBlank()) {
        val actions = mutableListOf<ChatAction>()
        if (visible) actions += ChatAction.DropPartialUser
        actions += ChatAction.RefreshEmpty
        return cleared.copy(actions = actions)
    }

    val actions = mutableListOf<ChatAction>()
    if (localEcho != null && localEcho == owner) {
        // 本地已落过一条用户消息：原地换成识别文本，别再叠一条
        if (visible) {
            actions += ChatAction.DropPartialUser
            actions += ChatAction.ReplaceLastUserBubble(text)
        }
        actions += ChatAction.PersistReplaceLastUser(owner, text)
    } else if (visible && s.hasPartialUser) {
        // 有未定稿气泡：原地提交（adapter 返回 true），只落库不新增
        actions += ChatAction.CommitPartialUser(text)
        actions += ChatAction.PersistAppend(owner, ROLE_USER, text)
    } else {
        actions += ChatAction.PersistAppend(owner, ROLE_USER, text)
        if (visible) actions += ChatAction.AddUserBubble(text)
    }
    actions += ChatAction.RefreshEmpty
    actions += ChatAction.Scroll(force = true)   // 用户刚说话：跟到底
    return cleared.copy(actions = actions, turnConvId = owner)
}

/**
 * 流式内容是否已经出现可见字符。
 *
 * 服务端首片有时只有 `\n`：此时若照常建气泡，三点会先消失、再闪出一条空行。
 * 渲染层据此把「建气泡」延后到第一个非空白字符出现，纯空白首片直接不画。
 */
fun hasVisibleText(text: String): Boolean = text.any { !it.isWhitespace() }

// 切会话恢复判定在 domain/session/RestoreReduce.kt（它属于会话域，不属聊天渲染）。

// ------------------------------------------------------------ 决策日志（一行一决策，不逐帧）
private fun logDecision(
    event: ChatEvent,
    snap: ChatSnapshot,
    step: ChatStep,
    log: (String) -> Unit,
) {
    val ownerChanged = snap.turnConvId != step.turnConvId
    val streamChanged = snap.streamConvId != step.streamConvId
    val name = when (event) {
        is ChatEvent.State -> "state"
        is ChatEvent.Delta -> "delta"
        is ChatEvent.Done -> "done"
        is ChatEvent.Transcript -> if (event.final) "final" else "partial"
        is ChatEvent.Interrupt -> "interrupt"
    }
    val shouldLog = when (event) {
        is ChatEvent.Delta -> ownerChanged || streamChanged   // 逐帧 delta 只在归属变化时记
        is ChatEvent.State, is ChatEvent.Done, is ChatEvent.Interrupt -> true
        is ChatEvent.Transcript -> event.final || step.actions.any { it is ChatAction.ShowPartialUser }
    }
    if (!shouldLog) return
    log(
        "[ui] chat $name owner=${step.turnConvId ?: "-"} stream=${step.streamConvId ?: "-"} " +
            "active=${snap.activeId} partial=${snap.hasPartialUser} actions=${step.actions.size}"
    )
}
