package com.zhiqiu.voice.feature.chat

import android.graphics.BitmapFactory
import android.net.Uri
import android.view.LayoutInflater
import android.view.View
import android.view.ViewGroup
import android.widget.ImageView
import android.widget.TextView
import androidx.recyclerview.widget.RecyclerView
import com.zhiqiu.voice.R
import com.zhiqiu.voice.data.Msg
import com.zhiqiu.voice.data.TYPE_AUDIO_FILE
import com.zhiqiu.voice.data.TYPE_IMAGE
import com.zhiqiu.voice.data.TYPE_TEXT
import com.zhiqiu.voice.data.TYPE_VIDEO
import com.zhiqiu.voice.domain.chat.TimeDivider
import com.zhiqiu.voice.domain.chat.hasVisibleText
import java.io.File
import java.io.FileInputStream
import com.zhiqiu.voice.databinding.ItemMessageBinding
import com.zhiqiu.voice.shared.diagnostics.VoiceLog

/**
 * 聊天气泡流：user 右侧主色气泡，知秋左侧容器色气泡；图片/音频文件按 type 特殊渲染。
 *
 * 流式回复（AiDelta）是**原地改最后一条**（notifyItemChanged）而不是每字插入，
 * 长回复也不会把 RecyclerView 刷爆。
 */
class ChatAdapter(
    val items: MutableList<Msg>,
    /** 「当前时刻」注入点：截图/单测固定时钟用；生产默认系统时钟。 */
    private val nowMs: () -> Long = System::currentTimeMillis
) : RecyclerView.Adapter<ChatAdapter.Holder>() {

    companion object {
        private const val TYPE_USER = 0
        private const val TYPE_AI = 1
        /** 三点气泡文案：一眼看懂「在想」，又不假装是正文。 */
        private const val TYPING_TEXT = "· · ·"
    }

    /** 正在流式生成的那条（AI）：delta 到了改它，done 了置 null。 */
    var streaming: Msg? = null
        private set

    /** 「思考中…」三点气泡：thinking 时挂上，首个 delta / 状态离开 thinking 时摘掉。 */
    private var typing: Msg? = null

    /**
     * 一条回复中途插进图片/视频后，前面的字已经定稿。
     * done 再来全文时只改最后一段，避免把前面的字再写一遍。
     */
    private var sealedText = ""

    /** 点开服务端推下来的图片或视频。path 是本机文件。 */
    var onOpenFile: ((path: String, mime: String) -> Unit)? = null

    /** 正在流式的那条当前绑着的 Holder（用来做只改文字、不整条重绑的增量刷新）。 */
    private var streamHolder: Holder? = null

    /** 边说边出的用户字幕：未定稿，不进会话存储。定稿后置空。 */
    private var partialUser: Msg? = null

    /** 判定用：当前是否有一条未定稿的用户字幕（不暴露 Msg 本身）。 */
    val hasPartialUser: Boolean get() = partialUser != null

    /**
     * 被打断过的回复：按 `role@ts` 记，不用对象引用 —— finalizeStream 会用 copy 换掉列表里的
     * Msg 实例（ts 不变），引用记法会让标记在定稿瞬间丢失。只活在本进程，不写会话台账。
     */
    private val interruptedKeys = mutableSetOf<String>()

    private fun keyOf(m: Msg): String = "${m.role}@${m.ts}"

    /** 本轮已收到的逐句原文（服务端随每句首帧下发），下标即句号。 */
    private val subtitleSentences = mutableListOf<String>()

    /** 正在朗读的句号；-1 = 没有在念（或已播完）。 */
    private var speakingSentence = -1

    /** 逐句字幕：记录第 i 句原文。乱序/重复下发都按句号归位，不追加。 */
    fun onSentence(i: Int, text: String) {
        if (i < 0) return
        while (subtitleSentences.size <= i) subtitleSentences.add("")
        subtitleSentences[i] = text
        refreshSubtitle()
    }

    /** 某句真正开播（或 -1 表示全部播完）：只改高亮，不动正文。 */
    fun onSentenceSpeaking(i: Int) {
        if (speakingSentence == i) return
        speakingSentence = i
        refreshSubtitle()
    }

    private fun refreshSubtitle() {
        val h = streamHolder ?: return
        if (h.bound !== streaming) return
        applySubtitle(h)
    }

    /** 给正在念的那句加背景色；其余情况还原成纯文本（避免 Span 残留）。 */
    private fun applySubtitle(h: Holder) {
        val body = h.b.tvText.text?.toString() ?: return
        val range = if (speakingSentence >= 0) {
            sentenceRange(body, subtitleSentences, speakingSentence)
        } else {
            null
        }
        if (range == null) {
            if (h.b.tvText.text is android.text.Spanned) h.b.tvText.text = body
            return
        }
        val sp = android.text.SpannableString(body)
        val c = h.b.tvText.currentTextColor
        val bg = android.graphics.Color.argb(
            40,
            android.graphics.Color.red(c),
            android.graphics.Color.green(c),
            android.graphics.Color.blue(c)
        )
        sp.setSpan(
            android.text.style.BackgroundColorSpan(bg),
            range.start, range.end,
            android.text.Spanned.SPAN_EXCLUSIVE_EXCLUSIVE
        )
        h.b.tvText.text = sp
    }

    /** 挂上三点气泡（重复调用幂等）；正在流式时不挂（已经有真气泡了）。 */
    fun showTyping() {
        if (typing != null || streaming != null) return
        val m = Msg(com.zhiqiu.voice.data.ROLE_ASSISTANT, TYPING_TEXT)
        items.add(m)
        typing = m
        notifyItemInserted(items.size - 1)
    }

    /** 摘掉三点气泡：delta/done/状态变化/切会话时都必须调，绝不留僵尸气泡。 */
    fun hideTyping() {
        val m = typing ?: return
        typing = null
        val idx = items.indexOf(m)
        if (idx >= 0) {
            items.removeAt(idx)
            notifyItemRemoved(idx)
        }
    }

    override fun getItemViewType(position: Int): Int =
        if (items[position].role == com.zhiqiu.voice.data.ROLE_USER) TYPE_USER else TYPE_AI

    override fun onCreateViewHolder(parent: ViewGroup, viewType: Int): Holder {
        val b = ItemMessageBinding.inflate(LayoutInflater.from(parent.context), parent, false)
        return Holder(b, viewType)
    }

    override fun getItemCount(): Int = items.size

    /** 上一条真实消息的时间；跳过 typing 占位。首条返回 null。 */
    private fun anchorTsBefore(position: Int): Long? {
        for (i in position - 1 downTo 0) {
            val prev = items[i]
            if (prev === typing) continue
            return prev.ts
        }
        return null
    }

    override fun onBindViewHolder(h: Holder, position: Int) {
        val m = items[position]

        // 时间分隔条（仿微信）：与上一条真实消息间隔够久才显示；
        // 三点占位既不自显，也不作为下一条的锚点。
        val anchor = anchorTsBefore(position)
        if (m !== typing && TimeDivider.shouldShowTime(anchor, m.ts)) {
            h.b.tvTime.text = TimeDivider.formatTimeLabel(m.ts, nowMs())
            h.b.tvTime.visibility = View.VISIBLE
        } else {
            h.b.tvTime.visibility = View.GONE
        }

        // 气泡外观按角色切：user 主色底 + 白字且**靠右**（聊天惯例：自己在右）；
        // 知秋容器色底 + 正文色靠左。列表 layout 里的 start 只是默认值，这里每绑一次都纠回来。
        val lp = h.b.bubble.layoutParams as android.widget.LinearLayout.LayoutParams
        lp.gravity = if (m.role == com.zhiqiu.voice.data.ROLE_USER) {
            android.view.Gravity.END
        } else {
            android.view.Gravity.START
        }
        h.b.bubble.layoutParams = lp
        if (m.role == com.zhiqiu.voice.data.ROLE_USER) {
            h.b.bubble.backgroundTintList = android.content.res.ColorStateList.valueOf(
                com.google.android.material.color.MaterialColors.getColor(
                    h.b.bubble, com.google.android.material.R.attr.colorPrimary
                )
            )
            h.b.tvText.setTextColor(
                com.google.android.material.color.MaterialColors.getColor(
                    h.b.tvText, com.google.android.material.R.attr.colorOnPrimary
                )
            )
        } else {
            h.b.bubble.backgroundTintList = android.content.res.ColorStateList.valueOf(
                com.google.android.material.color.MaterialColors.getColor(
                    h.b.bubble, com.google.android.material.R.attr.colorSurfaceContainerHigh
                )
            )
            h.b.tvText.setTextColor(
                com.google.android.material.color.MaterialColors.getColor(
                    h.b.tvText, com.google.android.material.R.attr.colorOnSurface
                )
            )
        }

        h.b.bubble.setOnClickListener(null)
        h.b.ivImage.setOnClickListener(null)
        when (m.type) {
            TYPE_IMAGE -> {
                h.b.ivImage.visibility = View.VISIBLE
                h.b.tvText.visibility = View.GONE
                loadImage(h.b.root.context, m.content, h.b.ivImage)
                if (m.content.startsWith("/")) {
                    val open = View.OnClickListener {
                        onOpenFile?.invoke(m.content, mimeOf(m.content, "image"))
                    }
                    h.b.bubble.setOnClickListener(open)
                    h.b.ivImage.setOnClickListener(open)
                }
            }
            TYPE_VIDEO -> {
                h.b.ivImage.visibility = View.GONE
                h.b.tvText.visibility = View.VISIBLE
                h.b.tvText.setTypeface(h.b.tvText.typeface, android.graphics.Typeface.NORMAL)
                h.b.tvText.text = h.b.root.context.getString(com.zhiqiu.voice.R.string.msg_video)
                if (m.content.startsWith("/")) {
                    h.b.bubble.setOnClickListener {
                        onOpenFile?.invoke(m.content, mimeOf(m.content, "video"))
                    }
                }
            }
            TYPE_AUDIO_FILE -> {
                h.b.ivImage.visibility = View.GONE
                h.b.tvText.visibility = View.VISIBLE
                h.b.tvText.text = "🎙 已发送语音文件（识别中…）"
                h.b.tvText.setTypeface(h.b.tvText.typeface, android.graphics.Typeface.ITALIC)
            }
            else -> {
                h.b.ivImage.visibility = View.GONE
                h.b.tvText.visibility = View.VISIBLE
                h.b.tvText.setTypeface(h.b.tvText.typeface, android.graphics.Typeface.NORMAL)
                h.b.tvText.text = m.content
            }
        }
        if (m === streaming) applySubtitle(h)

        // 草稿 / 被打断：淡化气泡 + 下方一行小字（tvMeta 本来就是给这种附注留的）。
        // 只淡化气泡本体，附注保持原色，否则标记自己也糊了。
        val look = bubbleLook(
            isPartial = m === partialUser,
            isInterrupted = keyOf(m) in interruptedKeys
        )
        h.b.bubble.alpha = look.dim
        val badgeText = when (look.badge) {
            BubbleBadge.DRAFT -> h.b.root.context.getString(R.string.msg_badge_draft)
            BubbleBadge.INTERRUPTED -> h.b.root.context.getString(R.string.msg_badge_interrupted)
            BubbleBadge.NONE -> null
        }
        h.b.tvMeta.text = badgeText
        h.b.tvMeta.visibility = if (badgeText == null) View.GONE else View.VISIBLE
        val mlp = h.b.tvMeta.layoutParams as android.widget.LinearLayout.LayoutParams
        mlp.gravity = if (m.role == com.zhiqiu.voice.data.ROLE_USER) {
            android.view.Gravity.END
        } else {
            android.view.Gravity.START
        }
        h.b.tvMeta.layoutParams = mlp

        // 记录这一格绑的是哪条消息：流式增量刷新据此判断「能不能就地改字」。
        h.bound = m
        if (streaming === m) streamHolder = h else if (streamHolder === h) streamHolder = null
    }

    override fun onViewRecycled(holder: Holder) {
        if (streamHolder === holder) streamHolder = null
        holder.bound = null
    }

    // ------------------------------------------------------------- 流式与增删
    fun beginAiStream(): Msg {
        streaming?.let { finalizeStream(null) }
        subtitleSentences.clear()
        speakingSentence = -1
        val m = Msg(com.zhiqiu.voice.data.ROLE_ASSISTANT, "")
        items.add(m)
        streaming = m
        notifyItemInserted(items.size - 1)
        return m
    }

    /**
     * delta 追加到流式气泡；没有流式气泡就先开一个（漏 delta 首片的兜底）。
     *
     * 只改**最后一条**；如果那条正好绑在屏幕上，就**只重设文字**，不走整条重绑
     * （省掉每帧重算 gravity / 取色 / typeface）。文本仍走 setText 而不是 append：
     * xml 里的 `autoLink` / `textIsSelectable` 只在 setText 时生效，必须保住。
     */
    fun appendDelta(text: String) {
        if (text.isEmpty()) return
        val cur = streaming
        // 首片可能只有换行：先不建气泡，否则三点消失后会闪一条空行
        if (cur == null && !hasVisibleText(text)) return
        val m = cur ?: beginAiStream()
        // 首片常是「\n + 正文」：只建气泡不够，前导换行会留在气泡顶部撑出一块空白，
        // 所以在首片处裁掉前导空白；后续 delta 原样接，不碰段内排版。
        val add = if (cur == null) text.trimStart() else text
        val idx = items.indexOf(m)
        items[idx] = m.copy(content = m.content + add)
        // Msg 是 val：直接替换列表里的引用，streaming 指向最新的
        streaming = items[idx]
        val h = streamHolder
        if (h != null && h.bound === m && m.type == TYPE_TEXT) {
            h.bound = items[idx]
            h.b.tvText.text = items[idx].content
            applySubtitle(h)
        } else {
            notifyItemChanged(idx)
        }
    }

    /** done：用服务端的全文定稿（比拼 delta 更准，也修掉「打印两遍」的老毛病）。 */
    fun finalizeStream(full: String?) {
        val sealed = sealedText
        sealedText = ""
        val m = streaming
        streaming = null
        if (m == null) return
        val idx = items.indexOf(m)
        if (idx < 0) return
        val incoming = full ?: m.content
        val rest = when {
            sealed.isEmpty() -> incoming.ifBlank { m.content }
            incoming.startsWith(sealed) -> incoming.removePrefix(sealed)
            else -> m.content
        }
        if (rest.isBlank()) {
            items.removeAt(idx)
            streamHolder = null
            notifyItemRemoved(idx)
        } else {
            val next = m.copy(content = rest)
            items[idx] = next
            // 能就地改字就别整条重绑：定稿会把原文换成 display_text（\n\n 折行版），
            // notifyItemChanged 会让气泡先按旧排版画一帧再重排，看起来就是「闪一下」。
            val h = streamHolder
            if (h != null && h.bound === m && next.type == TYPE_TEXT) {
                h.bound = next
                h.b.tvText.text = rest
            } else {
                notifyItemChanged(idx)
            }
        }
    }

    /** 回复中途插入服务端推来的图片或视频，前面已经出来的字先定稿。 */
    fun insertInbound(m: Msg) {
        hideTyping()
        val cur = streaming
        if (cur != null) {
            sealedText += cur.content
            streaming = null
            if (cur.content.isBlank()) {
                val idx = items.indexOf(cur)
                if (idx >= 0) {
                    items.removeAt(idx)
                    notifyItemRemoved(idx)
                }
            }
        }
        items.add(m)
        notifyItemInserted(items.size - 1)
    }

    /** 累积字幕：没有就插入一条用户气泡，有就原地改字。 */
    fun showPartialUser(text: String) {
        if (text.isEmpty()) return
        val cur = partialUser
        if (cur == null) {
            val m = Msg(com.zhiqiu.voice.data.ROLE_USER, text)
            items.add(m)
            partialUser = m
            notifyItemInserted(items.size - 1)
            return
        }
        val idx = items.indexOf(cur)
        if (idx < 0) {
            partialUser = null
            showPartialUser(text)
            return
        }
        items[idx] = cur.copy(content = text)
        partialUser = items[idx]
        notifyItemChanged(idx)
    }

    /** 定稿。返回 true 表示改的是刚才那条未定稿气泡（调用方再写入会话）。 */
    fun commitPartialUser(text: String): Boolean {
        val cur = partialUser ?: return false
        partialUser = null
        val idx = items.indexOf(cur)
        if (idx < 0) return false
        if (text.isBlank()) {
            items.removeAt(idx)
            notifyItemRemoved(idx)
            return true
        }
        items[idx] = cur.copy(content = text)
        notifyItemChanged(idx)
        return true
    }

    fun dropPartialUser() {
        val cur = partialUser ?: return
        partialUser = null
        val idx = items.indexOf(cur)
        if (idx >= 0) {
            items.removeAt(idx)
            notifyItemRemoved(idx)
        }
    }

    /**
     * 服务端判定的打断（barge-in）：给被打断的那条知秋回复打标记。
     *
     * 优先标正在流式的那条（打断可能发生在边生成边播时）；否则取最后一条已定稿的知秋回复。
     * 两点气泡不算回复，跳过。返回 false = 没有可标的目标。
     *
     * [canMarkLast]：思考期没有在途流、也没有出声，此时「最后一条」不是被打断的对象，
     * 不能给它误挂「已打断」（2026-11-12 实测：思考期点打断会把上一条正常回答标脏）。
     */
    fun markInterrupted(canMarkLast: Boolean): Boolean {
        val target = streaming
            ?: (if (canMarkLast) items.lastOrNull {
                it.role == com.zhiqiu.voice.data.ROLE_ASSISTANT && it !== typing
            } else null)
            ?: return false
        if (!interruptedKeys.add(keyOf(target))) return true
        val idx = items.indexOf(target)
        if (idx >= 0) notifyItemChanged(idx)
        return true
    }

    /**
     * 打断收尾：正在流式的气泡按当前内容封口，后续 delta 另起一条。
     *
     * 不封口会让下一轮回答继续追加进这条旧气泡（2026-11-12 实测：打断后新问题的回答
     * 写进了上一条「已打断」的气泡里）；也会让下一轮的 done 把旧内容整条覆盖掉。
     */
    fun endStream() {
        subtitleSentences.clear()
        speakingSentence = -1
        finalizeStream(null)
    }

    fun add(m: Msg) {
        hideTyping()
        streaming?.let { finalizeStream(null) }
        items.add(m)
        notifyItemInserted(items.size - 1)
    }

    fun replaceAll(list: List<Msg>) {
        typing = null
        partialUser = null
        sealedText = ""
        interruptedKeys.clear()
        subtitleSentences.clear()
        speakingSentence = -1
        streaming?.let { finalizeStream(null) }
        items.clear()
        items.addAll(list)
        notifyDataSetChanged()
    }

    private fun openStream(ctx: android.content.Context, uriStr: String) =
        if (uriStr.startsWith("/")) FileInputStream(File(uriStr))
        else ctx.contentResolver.openInputStream(Uri.parse(uriStr))

    private fun mimeOf(path: String, kind: String): String {
        return when (path.substringAfterLast('.', "").lowercase()) {
            "jpg", "jpeg" -> "image/jpeg"
            "png" -> "image/png"
            "webp" -> "image/webp"
            "gif" -> "image/gif"
            "bmp" -> "image/bmp"
            "mp4" -> "video/mp4"
            "mov" -> "video/quicktime"
            "webm" -> "video/webm"
            "mkv" -> "video/x-matroska"
            "3gp" -> "video/3gpp"
            else -> if (kind == "video") "video/*" else "image/*"
        }
    }

    private fun loadImage(ctx: android.content.Context, uriStr: String, iv: ImageView) {
        iv.tag = uriStr
        Thread {
            try {
                val size = 512
                val opt = BitmapFactory.Options().apply { inJustDecodeBounds = true }
                // 两次探测都用 use{} 兜底关流：解码自己抛错时也不会漏关
                openStream(ctx, uriStr)?.use { BitmapFactory.decodeStream(it, null, opt) }
                val sample = maxOf(1, minOf(opt.outWidth, opt.outHeight) / size)
                val opt2 = BitmapFactory.Options().apply { inSampleSize = sample }
                val bmp = openStream(ctx, uriStr)
                    ?.use { BitmapFactory.decodeStream(it, null, opt2) }
                iv.post {
                    if (iv.tag == uriStr) iv.setImageBitmap(bmp)
                }
            } catch (e: Exception) {
                // 不能静默吞：图片打不开是排障高频项（路径 / 权限 / 解码）
                VoiceLog.log("图片加载失败 | uri=$uriStr | ${e.javaClass.simpleName}")
                iv.post { iv.setImageDrawable(null) }
            }
        }.start()
    }

    class Holder(val b: ItemMessageBinding, viewType: Int) : RecyclerView.ViewHolder(b.root) {
        val tv: TextView = b.tvText
        /** 这一格当前绑的是哪条消息（增量刷新据此判断能否就地改字）。 */
        var bound: Msg? = null
    }
}
