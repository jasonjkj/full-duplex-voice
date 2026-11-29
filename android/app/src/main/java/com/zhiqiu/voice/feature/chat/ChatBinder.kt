package com.zhiqiu.voice.feature.chat

import android.text.Editable
import android.text.TextWatcher
import android.view.View
import androidx.recyclerview.widget.LinearLayoutManager
import com.zhiqiu.voice.common.listener.ListenerScope
import com.zhiqiu.voice.common.listener.PageBinder
import com.zhiqiu.voice.common.streaming.FrameAction
import com.zhiqiu.voice.common.streaming.StreamDisposition
import com.zhiqiu.voice.common.streaming.StreamThrottle
import com.zhiqiu.voice.common.streaming.frameAfterFlush
import com.zhiqiu.voice.common.streaming.frameAfterPush
import com.zhiqiu.voice.data.Msg
import com.zhiqiu.voice.databinding.PageChatBinding

/** 对话页需要宿主做的事：发送/附件/通话键/打断键/状态行/恢复麦/打开媒体。 */
interface ChatHost {
    /** 空会话欢迎语：称呼由宿主读配置后给出，Binder 不直接读 Prefs。 */
    fun helloText(): String
    fun onSendClicked()
    fun onMicClicked()
    fun onBargeClicked()
    fun onMicHoldClicked()
    fun onOpenMedia(path: String, mime: String)
}

/**
 * 对话页装配（V2）：气泡流、输入栏、打断键外观、流式帧合流。
 *
 * 分类依据：这些控件与调度只服务对话页（会话页/日志页/设置页都不碰），
 * 因此归 `feature/chat` 而不是 `shared`。判定（归属/typing/partial）仍在 `domain/chat`，
 * 本类只负责「按指令动哪个 View」与「增量怎么按帧合并成一次重绘」。
 *
 * 生命周期同其它 Binder：只持构造时传入的 View / host **引用**；[detach] 幂等，
 * 摘掉监听、取消已排的 flush、清空待吐帧，并把引用（含 renderer）置 null ——
 * 与其它三个 Binder 对齐，销毁后不再吊住宿主或 View 树。
 * 唯一调用点 `MainActivity.onDestroy()`。置空前提：宿主的异步回调（收媒体）
 * 已补 `isDestroyed` 守卫，不会在销毁后再调进来。
 */
class ChatBinder(
    page: PageChatBinding,
    chatHost: ChatHost,
) : PageBinder {
    private var views: PageChatBinding? = page
    private var host: ChatHost? = chatHost
    private val scope = ListenerScope()
    val adapter = ChatAdapter(mutableListOf())
    private var renderer: ChatRenderer? = ChatRenderer(page, adapter)

    /**
     * 流式 delta 节流：服务端逐片推，界面按帧合并重绘。
     * 收尾必须 flush（turn 结束用服务端全文定稿，不依赖它）；切会话/挂断一律丢弃。
     */
    private val streamFrame = StreamThrottle()
    private val streamFlush = Runnable { flushFrame() }

    private val inputWatcher = object : TextWatcher {
        override fun onTextChanged(s: CharSequence?, start: Int, before: Int, count: Int) {
            val btn = views?.btnSend ?: return
            btn.visibility = if (s.isNullOrBlank()) View.GONE else View.VISIBLE
        }

        override fun beforeTextChanged(s: CharSequence?, start: Int, count: Int, after: Int) = Unit
        override fun afterTextChanged(s: Editable?) = Unit
    }

    fun setup() {
        val b = views ?: return
        val h = host ?: return
        b.tvHello.text = h.helloText()
        adapter.onOpenFile = { path, mime -> host?.onOpenMedia(path, mime) }
        b.rvChat.layoutManager = LinearLayoutManager(b.root.context).apply { stackFromEnd = true }
        b.rvChat.adapter = adapter

        // 输入：有字→显示发送；空输入→整颗收起（不留占位）
        b.edtInput.addTextChangedListener(inputWatcher)
        b.btnSend.setOnClickListener(scope.guard { _: View -> host?.onSendClicked() })
        // 输入栏左侧「+」：直接开系统图库发图
        // 「接通 / 挂断」在顶部标题栏（外壳层），不归本页 Binder 装配
        b.btnBarge.setOnClickListener(scope.guard { _: View -> host?.onBargeClicked() })
        b.tvMicHold.setOnClickListener(scope.guard { _: View -> host?.onMicHoldClicked() })
        scope.onDetach {
            b.rvChat.removeCallbacks(streamFlush)
            b.edtInput.removeTextChangedListener(inputWatcher)
        }
    }

    // ------------------------------------------------------------ 消息流副作用

    fun hasPartialUser(): Boolean = adapter.hasPartialUser

    fun replaceAll(list: List<Msg>) = adapter.replaceAll(list)

    fun showTyping() = adapter.showTyping()
    fun hideTyping() = adapter.hideTyping()
    fun dropPartialUser() = adapter.dropPartialUser()
    fun commitPartialUser(text: String) = adapter.commitPartialUser(text)
    fun showPartialUser(text: String) = adapter.showPartialUser(text)
    fun addUserBubble(text: String) = adapter.add(Msg(com.zhiqiu.voice.data.ROLE_USER, text))

    fun insertInbound(m: Msg) = adapter.insertInbound(m)

    /** 打断：标记被打断的气泡；[canMarkLast] 见 [ChatAdapter.markInterrupted]。 */
    fun markInterrupted(canMarkLast: Boolean) = adapter.markInterrupted(canMarkLast)

    /** 打断收尾：先把攒着的尾巴吐进旧气泡，再封口 —— 后续回答另起一条。 */
    fun endStreamOnInterrupt() {
        flushFrame()
        adapter.endStream()
    }
    fun onSentence(i: Int, text: String) = adapter.onSentence(i, text)
    fun onSentenceSpeaking(i: Int) = adapter.onSentenceSpeaking(i)
    fun appendStreamText(text: String) = adapter.appendDelta(text)
    fun finalizeStream(text: String?) = adapter.finalizeStream(text)
    fun replaceLastUserBubble(text: String) = renderer?.updateLastUserBubble(text)
    fun refreshEmpty() = renderer?.refreshEmpty()
    fun setEmptyVisible(visible: Boolean) {
        views?.llEmpty?.visibility = if (visible) View.VISIBLE else View.GONE
    }

    fun scroll(force: Boolean = false) = renderer?.scrollToBottom(force)

    // ------------------------------------------------------------ 流式帧合流

    /** 高额 delta：先攒一帧再画；不然每片一次 setText，长回答就是自己拖自己。 */
    fun pushDelta(text: String) {
        val f = frameAfterPush(streamFrame.push(text), streamFrame.delayMs())
        if (views == null) return
        applyFrame(f)
    }

    /** 攒着的增量到点了：现在画一帧。 */
    fun flushFrame() {
        if (views == null) return
        views?.rvChat?.removeCallbacks(streamFlush)
        applyFrame(frameAfterFlush(streamFrame.flush()))
    }

    /** 攒着的尾巴整段丢掉（切会话 / 断链 / 挂断）：不允许跨会话吐字。 */
    fun dropFrame() {
        views?.rvChat?.removeCallbacks(streamFlush)
        streamFrame.clear()
    }

    /** 收尾派发：还在当前会话就吐完尾帧（FLUSH），否则整段丢弃。 */
    fun finishStream(disposition: StreamDisposition) {
        if (disposition == StreamDisposition.FLUSH) flushFrame() else dropFrame()
    }

    private fun applyFrame(f: FrameAction) {
        when (f) {
            is FrameAction.Draw -> renderer?.applyStreamChunk(f.text)
            is FrameAction.Wait -> scheduleFlush(f.delayMs)
            FrameAction.Idle -> Unit
        }
    }

    /** 未到帧点：安排一次定时 flush（同一时间只排一个，避免叠加）。 */
    private fun scheduleFlush(delayMs: Long) {
        val rv = views?.rvChat ?: return
        rv.removeCallbacks(streamFlush)
        rv.postDelayed(streamFlush, delayMs)
    }

    // ------------------------------------------------------------ 输入栏

    fun inputText(): String = views?.edtInput?.text?.toString() ?: ""

    fun clearInput() {
        views?.edtInput?.setText("")
    }

    // ------------------------------------------------------------ 外观

    /** 顶部涟漪带：只在「通话中 · 知秋说话中」出现，其余时刻退出动画。 */
    fun renderRipple(active: Boolean) {
        views?.vRipple?.setActive(active)
    }

    fun renderLevel(rms: Float) {
        views?.vRipple?.setLevel(rms)
    }

    /** 出声时才露出「打断」；挂断/暂停一律收起。 */
    fun renderBarge(visible: Boolean) {
        views?.btnBarge?.visibility = if (visible) View.VISIBLE else View.GONE
    }

    /** 被占让路的「恢复麦克风」提示条。 */
    fun renderMicHold(visible: Boolean) {
        views?.tvMicHold?.visibility = if (visible) View.VISIBLE else View.GONE
    }

    /** 空会话欢迎语（称呼改了要重画）。 */
    fun renderHello(text: String) {
        views?.tvHello?.text = text
    }

    override fun detach() {
        if (!scope.alive) return
        views?.let { b ->
            b.btnSend.setOnClickListener(null)
            b.btnBarge.setOnClickListener(null)
            b.tvMicHold.setOnClickListener(null)
            b.rvChat.adapter = null
        }
        adapter.onOpenFile = null
        // 注释写的「清空待吐帧」必须真的做：先丢缓存，再摘监听/定时器
        dropFrame()
        scope.detach()
        // 与 Sessions/Logs/Settings 对齐：置空引用，销毁后不再吊住宿主与 View 树
        renderer = null
        views = null
        host = null
    }
}
