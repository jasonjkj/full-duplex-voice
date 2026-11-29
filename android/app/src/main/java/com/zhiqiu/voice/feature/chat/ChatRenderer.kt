package com.zhiqiu.voice.feature.chat

import android.view.View
import androidx.recyclerview.widget.LinearLayoutManager
import com.zhiqiu.voice.data.ROLE_USER
import com.zhiqiu.voice.data.TYPE_TEXT
import com.zhiqiu.voice.databinding.PageChatBinding

/**
 * 对话页渲染器（V1）：只做「指令 → View」，不含任何判定。
 *
 * 边界（主人拍板的四条，任一不满足即退回）：
 *  1. 不是 Fragment/Activity；
 *  2. 无生命周期回调、不自己注册监听器；
 *  3. 不复制业务状态：会话归属、流式文本、micOn 等仍归 `MainActivity`；
 *     这里只有「滚动动画是否在排队」这种一次性的 View 局部标志；
 *  4. 不持有 Activity：只持 [PageChatBinding] 与其 Adapter，由 Activity 传参，
 *     Activity 在 `onDestroy` 时随 Activity 一起释放（本类不注册任何回调，无需解绑）。
 *
 * 为什么这一刀切在这里：`scrollChat` / `refreshEmpty` / `applyStreamChunk` /
 * `updateLastUserBubble` 是纯 View 副作用且被十余处调用，判断已在批 1 上移到
 * `ChatRenderReduce`；剩下的只有「谁在什么时机动哪个 View」，适合单独成类。
 * 判定与副作用的分界线：**能返回数据的一律留纯模块，只能改 View 的进本类**。
 *
 * 本机无法 JVM 驱动（见测试用例集 §0 探针），对应验证全部是 MAN-01..05 / E2E-01..05。
 */
class ChatRenderer(
    private val chat: PageChatBinding,
    private val adapter: ChatAdapter,
) {

    /** 已有一帧滚动在排队：流式期间别一帧叠一次 smoothScroll（会打断上一个动画）。 */
    private var scrollPending = false

    /**
     * 贴底滚动。用户已经上翻看历史时（[force]=false）不拽人。
     *
     * 判据与日志页同一套：最后可见项 ≥ 总数-2 视为「在底部附近」。
     */
    fun scrollToBottom(force: Boolean = false) {
        val rv = chat.rvChat
        val lm = rv.layoutManager as? LinearLayoutManager
        val nearBottom = lm == null ||
            lm.findLastVisibleItemPosition() >= adapter.itemCount - 2
        if (!force && !nearBottom) return
        if (scrollPending) return
        scrollPending = true
        rv.post {
            scrollPending = false
            rv.smoothScrollToPosition((adapter.itemCount - 1).coerceAtLeast(0))
        }
    }

    /** 空态插画：列表空才显示（草稿/新会话都走这一条）。 */
    fun refreshEmpty() {
        chat.llEmpty.visibility =
            if (adapter.itemCount == 0) View.VISIBLE else View.GONE
    }

    /** 流式一帧：追加到 AI 气泡 → 空态复核 → 贴底。 */
    fun applyStreamChunk(text: String) {
        adapter.appendDelta(text)
        refreshEmpty()
        scrollToBottom()
    }

    /** 把最后一条用户气泡的文字换掉（本地回声被识别文本替换时用）。 */
    fun updateLastUserBubble(text: String) {
        val items = adapter.items
        for (i in items.indices.reversed()) {
            if (items[i].role == ROLE_USER) {
                items[i] = items[i].copy(content = text, type = TYPE_TEXT)
                adapter.notifyItemChanged(i)
                return
            }
        }
    }
}
