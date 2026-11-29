package com.zhiqiu.voice.data

import org.json.JSONObject

/**
 * 会话：一条「和知秋聊到一半」的上下文。**客户端持真源**，服务端不落盘
 * （重连时在 hello 里把 `session_id` + `history` 带给它重建上下文，见 [ClientMsgs.hello]）。
 *
 * 纯 Kotlin + org.json，**无 Android 依赖**，JVM 单测可直接跑。
 */
const val ROLE_USER = "user"
const val ROLE_ASSISTANT = "assistant"

/** 单条会话最多留这么多运转消息，超了丢最旧（防止长时间聊爆内存与注入体积）。 */
const val MAX_MESSAGES = 200

/** 消息类型：text 进 LLM 历史；image/video 只做展示（本机选的，或服务端 MEDIA: 推下来的）。 */
const val TYPE_TEXT = "text"
const val TYPE_IMAGE = "image"
const val TYPE_VIDEO = "video"
const val TYPE_AUDIO_FILE = "audio_file"

data class Msg(
    val role: String,
    val content: String,
    val ts: Long = System.currentTimeMillis(),
    val type: String = TYPE_TEXT
)

data class Conversation(
    val id: String,
    var title: String = "",
    val createdAt: Long = System.currentTimeMillis(),
    var updatedAt: Long = createdAt,
    val messages: MutableList<Msg> = mutableListOf(),
    /**
     * 服务端签发的会话键（`ready.session_id`）。本地 [id] 是台账主键，**永远不变**；
     * 这个字段只用于下次握手时接回同一条上游链（服务端 reset 换键后必须采纳，否则重连回旧键）。
     * 缺省 null = 还没握手过，按 [id] 走。
     */
    var serverId: String? = null
)

// ------------------------------------------------------------------ 序列化
fun Msg.toJson(): JSONObject =
    JSONObject().put("role", role).put("content", content).put("ts", ts)
        .put("type", type)

fun Conversation.toJson(): JSONObject =
    JSONObject()
        .put("id", id)
        .put("title", title)
        .put("created_at", createdAt)
        .put("updated_at", updatedAt)
        // 只在采纳过服务端键时才写：老台账没有该字段，读回仍是 null（行为与改造前一致）
        .apply { serverId?.let { put("server_id", it) } }
        .put("messages", org.json.JSONArray().apply { messages.forEach { put(it.toJson()) } })

/** 解析一条会话；**任何字段缺失/类型不对都不抛**，坏数据宁可丢这一条也不炸 App。 */
fun parseConversation(o: JSONObject): Conversation? {
    val id = o.optString("id", "").takeIf { it.isNotBlank() } ?: return null
    val msgs = mutableListOf<Msg>()
    val arr = o.optJSONArray("messages")
    if (arr != null) {
        for (i in 0 until arr.length()) {
            val m = arr.optJSONObject(i) ?: continue
            val role = m.optString("role", "")
            val content = m.optString("content", "")
            if (role != ROLE_USER && role != ROLE_ASSISTANT) continue
            if (content.isBlank()) continue
            msgs.add(
                Msg(role, content, m.optLong("ts", System.currentTimeMillis()),
                    m.optString("type", TYPE_TEXT))
            )
        }
    }
    val created = o.optLong("created_at", System.currentTimeMillis())
    return Conversation(
        id = id,
        title = o.optString("title", ""),
        createdAt = created,
        updatedAt = o.optLong("updated_at", created),
        messages = msgs,
        serverId = o.optStringOrNull("server_id")
    )
}

private fun JSONObject.optStringOrNull(key: String): String? =
    if (has(key) && !isNull(key)) opt(key)?.toString()?.takeIf { it.isNotBlank() } else null
