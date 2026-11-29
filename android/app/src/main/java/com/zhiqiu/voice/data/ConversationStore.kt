package com.zhiqiu.voice.data

import org.json.JSONArray
import org.json.JSONObject
import java.io.File

/**
 * 会话台账：**会话列表的唯一真源**（服务端不存历史，只是被注入的一方）。
 *
 * 四条纪律：
 *  1. **本地优先**：读写只碰一个 JSON 文件；读失败 = 空台账，绝不因坏文件起不来 App。
 *  2. **有上限**：超过 [maxKeep] 条自动淘汰最旧的（当前正在用的那条不淘汰）。
 *  3. **写就落盘**：每次改完立刻 save（进程被杀也不丢刚说的话）。
 *  4. **草稿态不落库**：新建只是内存草稿，首条消息才转正；列表只认真实的会话
 *     （2026-11-04 拍板：连点新建不该攒出一屏「新会话」）。
 */
class ConversationStore(
    private val file: File,
    override var maxKeep: Int = 10
) : ConversationRepository {

    companion object {
        const val VERSION = 1
        /** 列表标题上限（按字符计，含中日韩与 emoji 的码点，不按 UTF-16 下标）。 */
        const val TITLE_MAX = 16
        const val TITLE_ELLIPSIS = "…"

        fun newId(): String {
            val chars = "0123456789abcdef"
            return (1..8).map { chars[kotlin.random.Random.nextInt(chars.length)] }.joinToString("")
        }

        /** 首条消息定名：≤ 16 字原样，超长截断加省略号（按码点切，切不坏代理对）。 */
        internal fun titleOf(text: String): String {
            val t = text.trim()
            val count = t.codePointCount(0, t.length)
            if (count <= TITLE_MAX) return t
            val end = t.offsetByCodePoints(0, TITLE_MAX)
            return t.substring(0, end) + TITLE_ELLIPSIS
        }
    }

    private val items = LinkedHashMap<String, Conversation>()

    /** 当前正在聊的那条；未落库的新建会话只活在这里。 */
    private var draft: Conversation? = null
    private var activeId: String? = null

    override fun load() {
        items.clear()
        draft = null
        activeId = null
        val txt = try {
            if (!file.exists()) return
            file.readText()
        } catch (e: Exception) {
            return
        }
        try {
            val root = JSONObject(txt)
            val arr = root.optJSONArray("items") ?: JSONArray()
            for (i in 0 until arr.length()) {
                val c = parseConversation(arr.optJSONObject(i) ?: continue) ?: continue
                items[c.id] = c
            }
            // 升级迁移：旧版「建即落库」留下的空会话（无消息无标题）不是真会话，清掉
            items.filterValues { it.messages.isEmpty() && it.title.isBlank() }
                .keys.forEach { items.remove(it) }
            activeId = root.optStringOrNull("active")?.takeIf { items.containsKey(it) }
        } catch (_: Exception) {
            // 坏文件：宁可从空台账开始，也不让 App 崩在这一步
        }
    }

    fun save() {
        val root = JSONObject()
            .put("v", VERSION)
            // 草稿不是持久会话，active 只落已入册的 id，免得重启后指向不存在的条目
            .put("active", activeId?.takeIf { items.containsKey(it) } ?: "")
            .put("items", JSONArray().apply { items.values.forEach { put(it.toJson()) } })
        try {
            file.parentFile?.mkdirs()
            val tmp = File(file.absolutePath + ".tmp")
            tmp.writeText(root.toString())
            if (!tmp.renameTo(file)) tmp.copyTo(file, overwrite = true)
        } catch (_: Exception) {
            // 写盘失败不影响内存台账（可能是只读分区，UI 仍可用）
        }
    }

    /** 正在聊的那条；没有就开一条**内存草稿**（首条消息前不落库）。 */
    override fun active(): Conversation {
        val id = activeId
        if (id != null) {
            items[id]?.let { return it }
            draft?.takeIf { it.id == id }?.let { return it }
        }
        return create()
    }

    /** 列表：只含已落库的会话，最近更新在前。 */
    override fun list(): List<Conversation> = items.values.sortedByDescending { it.updatedAt }

    override fun get(id: String): Conversation? = items[id] ?: draft?.takeIf { it.id == id }

    /** 新建 = 草稿：只切当前会话，不写盘；首条消息由 [append] 负责转正。 */
    override fun create(title: String): Conversation {
        val c = Conversation(id = newId(), title = title)
        draft = c
        activeId = c.id
        return c
    }

    override fun delete(id: String) {
        if (draft?.id == id) {
            draft = null
            if (activeId == id) activeId = null
            return
        }
        items.remove(id) ?: return
        // 删的是当前会话就切到剩下的最近一条；一条不剩则留空（active() 会给草稿），
        // **绝不**在这里补一条空会话。
        if (activeId == id) activeId = list().firstOrNull()?.id
        save()
    }

    override fun setActive(id: String) {
        if (draft?.id == id) {
            activeId = id
            return
        }
        if (!items.containsKey(id)) return
        // 离开草稿即丢弃（豆包/微信式：没说的话不留痕）
        draft = null
        activeId = id
        save()
    }

    fun clearAll() {
        items.clear()
        draft = null
        activeId = null
        save()
    }

    /** 追加一条消息：草稿在首条非空消息时转正；动更新时间、顺带生成标题。 */
    override fun append(id: String, role: String, content: String, type: String) {
        if (content.isBlank()) return
        val c = get(id) ?: return
        c.messages.add(Msg(role, content, type = type))
        trimMessages(c)
        if (c.title.isBlank() && role == ROLE_USER) c.title = titleOf(content)
        c.updatedAt = System.currentTimeMillis()
        if (draft?.id == id) promote(c) else trim()
        save()
    }

    /**
     * 用服务端 transcript 回填最后一条**本地占位**的用户消息（文本发送 / 音频文件发送）。
     * 找不到占位就不动（说明是纯语音输入，走正常 append 路径）。
     */
    override fun replaceLastUser(id: String, content: String, type: String) {
        val c = get(id) ?: return
        val last = c.messages.lastOrNull() ?: return
        if (last.role != ROLE_USER) return
        val idx = c.messages.size - 1
        c.messages[idx] = last.copy(content = content, type = type, ts = System.currentTimeMillis())
        if (c.title.isBlank()) c.title = titleOf(content)
        c.updatedAt = System.currentTimeMillis()
        if (draft?.id == id) promote(c) else trim()
        save()
    }

    /**
     * 回答归属：只认**发起该轮**时捕获的会话 id；缺失才回落当前会话。
     * 调用方必须在轮次开始时记下 id，绝不能回答完成时再读 active()（会串会话）。
     */
    fun answerOwner(originId: String?, currentActiveId: String): String? = originId ?: currentActiveId

    /**
     * 采纳服务端签发的会话键（`ready.session_id`）：只更新上游链指针，**不动本地 [Conversation.id]**。
     * 草稿不落盘（与「没说话不留痕」一致），转正时随会话一起写入；未知 id 静默忽略。
     */
    fun setServerId(id: String, serverId: String) {
        val c = get(id) ?: return
        if (c.serverId == serverId) return
        c.serverId = serverId
        if (draft?.id != id) save()
    }

    /** 喂给 hello 的历史：只带 text 消息（图片/文件不做 LLM 上下文），取最近 [turns] 条按时间序。 */
    override fun historyFor(id: String, turns: Int): List<Pair<String, String>> {
        val c = get(id) ?: return emptyList()
        return c.messages.filter { it.type == TYPE_TEXT }.takeLast(turns).map { it.role to it.content }
    }

    /** 草稿转正：入册、成为当前会话，并按上限淘汰。 */
    private fun promote(c: Conversation) {
        draft = null
        items[c.id] = c
        activeId = c.id
        trim()
    }

    private fun trimMessages(c: Conversation) {
        if (c.messages.size > MAX_MESSAGES) {
            c.messages.subList(0, c.messages.size - MAX_MESSAGES).clear()
        }
    }

    /** 淘汰：超过上限删最旧，**当前会话豁免**（删了用户正在聊的等于数据丢失）。 */
    private fun trim() {
        if (maxKeep <= 0) return
        val keep = activeId
        while (items.size > maxKeep) {
            val victim = items.values
                .filter { it.id != keep }
                .minByOrNull { it.updatedAt }
                ?: return
            items.remove(victim.id)
        }
    }

    private fun JSONObject.optStringOrNull(key: String): String? =
        if (has(key) && !isNull(key)) opt(key)?.toString() else null
}
