package com.zhiqiu.voice.feature.sessions

import android.view.LayoutInflater
import android.view.ViewGroup
import androidx.recyclerview.widget.RecyclerView
import com.zhiqiu.voice.data.Conversation
import com.zhiqiu.voice.databinding.ItemSessionBinding
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/** 会话列表：标题 + 最近一条预览 + 更新时间；点=切换，垃圾桶=删除。 */
class SessionAdapter(
    private val items: List<Conversation>,
    private val activeId: String?,
    private val onClick: (Conversation) -> Unit,
    private val onDelete: (Conversation) -> Unit
) : RecyclerView.Adapter<SessionAdapter.Holder>() {

    private val fmt = SimpleDateFormat("MM-dd HH:mm", Locale.getDefault())

    override fun onCreateViewHolder(parent: ViewGroup, position: Int): Holder {
        val b = ItemSessionBinding.inflate(LayoutInflater.from(parent.context), parent, false)
        return Holder(b)
    }

    override fun getItemCount(): Int = items.size

    override fun onBindViewHolder(h: Holder, position: Int) {
        val c = items[position]
        h.b.tvTitle.text = c.title.ifBlank { h.b.root.context.getString(com.zhiqiu.voice.R.string.session_new) }
        val last = c.messages.lastOrNull()
        h.b.tvPreview.text = if (last == null)
            h.b.root.context.getString(com.zhiqiu.voice.R.string.session_new)
        else sessionSummary(c)
        h.b.root.strokeWidth = if (c.id == activeId)
            h.b.root.context.resources.getDimensionPixelSize(com.zhiqiu.voice.R.dimen.active_stroke)
        else 0
        h.b.root.setOnClickListener { onClick(c) }
        h.b.icDelete.setOnClickListener { onDelete(c) }
    }

    class Holder(val b: ItemSessionBinding) : RecyclerView.ViewHolder(b.root)
}
