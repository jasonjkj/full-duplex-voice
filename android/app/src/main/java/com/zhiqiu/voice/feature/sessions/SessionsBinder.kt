package com.zhiqiu.voice.feature.sessions

import android.view.View
import androidx.appcompat.app.AlertDialog
import androidx.recyclerview.widget.LinearLayoutManager
import com.zhiqiu.voice.R
import com.zhiqiu.voice.common.listener.ListenerScope
import com.zhiqiu.voice.common.listener.PageBinder
import com.zhiqiu.voice.data.Conversation
import com.zhiqiu.voice.data.ConversationStore
import com.zhiqiu.voice.databinding.PageSessionsBinding

/** 会话页需要 Activity 做的动作；Binder 不持有 Activity 的状态副本。 */
interface SessionsHost {
    fun onNewConversation()
    fun onOpen(c: Conversation)
    fun onDelete(c: Conversation)
}

/**
 * 会话页装配（V2）：列表 + 新建按钮 + 删除确认。
 *
 * 生命周期（主人五条硬条件）：
 *  - 只持构造时传入的 View / store / host **引用**，不缓存任何业务状态；
 *  - [detach] 幂等，摘掉监听并把引用置 null；
 *  - 唯一调用点是 `MainActivity.onDestroy()`（在 `super.onDestroy()` 之前）。
 */
class SessionsBinder(
    views: PageSessionsBinding,
    store: ConversationStore,
    host: SessionsHost,
) : PageBinder {
    private val scope = ListenerScope()
    private var views: PageSessionsBinding? = views
    private var store: ConversationStore? = store
    private var host: SessionsHost? = host
    private var adapter: SessionAdapter? = null
    /** 删除确认框：detach 时必须关掉，否则它会把已销毁的 Activity 吊在窗口上（leaked window）。 */
    private var dialog: AlertDialog? = null

    fun setup() {
        val b = views ?: return
        store ?: return
        host ?: return
        b.rvSessions.layoutManager = LinearLayoutManager(b.root.context)
        b.rvSessions.adapter = makeAdapter()
        b.fabNewSession.setOnClickListener(scope.guard { _: View -> host?.onNewConversation() })
    }

    /** 重画列表（切到会话页 / 新建 / 删除后调用）。 */
    fun refresh() {
        val b = views ?: return
        val s = store ?: return
        adapter = makeAdapter()
        b.rvSessions.adapter = adapter
        b.tvSessionsEmpty.visibility = if (s.list().isEmpty()) View.VISIBLE else View.GONE
    }

    private fun makeAdapter(): SessionAdapter? {
        val s = store ?: return null
        return SessionAdapter(
            s.list(), s.active().id,
            onClick = scope.guard { c: Conversation -> host?.onOpen(c) },
            onDelete = scope.guard { c: Conversation -> confirmDelete(c) },
        )
    }

    private fun confirmDelete(c: Conversation) {
        val b = views ?: return
        dialog?.takeIf { it.isShowing }?.dismiss()
        dialog = AlertDialog.Builder(b.root.context)
            .setTitle(R.string.session_delete_title)
            .setMessage(R.string.session_delete_body)
            .setPositiveButton(R.string.action_delete) { _, _ ->
                if (scope.alive) host?.onDelete(c)
            }
            .setNegativeButton(R.string.action_cancel, null)
            .show()
    }

    override fun detach() {
        if (!scope.alive) return
        dialog?.takeIf { it.isShowing }?.dismiss()
        dialog = null
        views?.fabNewSession?.setOnClickListener(null)
        // 行内点击/删除监听随 adapter 一起丢弃（RecyclerView 会回收子 View）
        views?.rvSessions?.adapter = null
        scope.detach()
        adapter = null
        store = null
        host = null
        views = null
    }
}
