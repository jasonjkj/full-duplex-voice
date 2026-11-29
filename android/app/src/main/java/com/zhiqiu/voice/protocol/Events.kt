package com.zhiqiu.voice.protocol

import org.json.JSONArray
import com.zhiqiu.voice.domain.overrides.ActiveOverrides
import com.zhiqiu.voice.domain.overrides.OverrideMenu
import org.json.JSONObject

/**
 * S→C / C→S 的 JSON 层（纯逻辑，JVM 可测）。
 *
 * 纪律：**未知 type 一律丢弃并返回 null**——服务端将来加事件类型时老客户端不能崩
 * （对齐 `web/src/voice.ts` 的 `narrowServerEvent`）。
 */
sealed class ServerEvent {

    /** 握手应答：内含客户端该 dumb 执行的一切建议参数 */
    data class Ready(
        val protocol: Int,
        val sessionId: String?,
        val asrState: String?,
        /** 「听」槽实际生效的 provider（不含 key）；对话页状态行据此判断是否偏离默认。 */
        val asrProvider: String?,
        val llmProvider: String?,
        val llmModel: String?,
        val ttsChain: List<String>,
        val bargeMode: String?,
        val bargeInRms: Float?,
        val frameMs: Int?,
        /**
         * 当前生效的打断关键词（服务端 `barge.keywords`）。
         * **老服务端不下发 → 空列表**（不崩、不影响其它字段默认行为）。
         */
        val bargeKeywords: List<String> = emptyList(),
        /** 服务端分发的槽位菜单（真源在服务端，手机只按 kind 渲染）。 */
        val overrideMenu: OverrideMenu = OverrideMenu(),
        /** 本连接**实际生效**的覆盖（服务端已过滤，非法值不会回来）。 */
        val activeOverrides: ActiveOverrides = ActiveOverrides(),
        /** 服务端是否发 turn_final 定界帧（P1 根治能力位）。 */
        val turnFinal: Boolean? = null
    ) : ServerEvent()

    data class Warming(val component: String?, val state: String?, val etaMs: Long? = null) : ServerEvent()
    /**
     * `sessionId` 只在服务端 reset 换代时带（`send_state(..., session_id=…)`）：
     * 客户端必须像对待 `ready.session_id` 一样采纳，否则下次自动重连把旧键带回去。
     * 其它状态帧 / 老服务端不带 → null，**不得据此清空本地已有的键**。
     */
    data class State(val v: String, val sessionId: String? = null) : ServerEvent()
    data class Transcript(val text: String?, val isFinal: Boolean) : ServerEvent()
    data class Delta(val text: String?) : ServerEvent()
    /** 逐句字幕：第 i 句（自 0 起）的原文，抵达时机与该句音频同刻。 */
    data class Sentence(val i: Int, val text: String?) : ServerEvent()
    /**
     * 服务端打断。`retainMs > 0` = 误打断续播：保留未播队列、最多等这么久；
     * 缺省 / 0 = 丢弃队列（与改造前一致）。
     */
    data class Interrupt(val gen: Int, val seq: Int, val source: String?,
                         val retainMs: Int = 0) : ServerEvent()
    data class Done(val text: String?, val gen: Int?, val seq: Int?, val displayText: String? = null) : ServerEvent()
    data class TurnFinal(val gen: Int, val seq: Int) : ServerEvent()
    /** 二期-4：先冻结播放（缓冲/播放位置都保留），等 resume 或 interrupt。 */
    data class AudioPause(val gen: Int, val seq: Int) : ServerEvent()
    /** 二期-4：误判成立 → 从断点接着播。 */
    data class AudioResume(val gen: Int, val seq: Int) : ServerEvent()
    /**
     * 服务端撤回在途媒体分片：`gen:seq` 这一组作废（打断取消 / 分片中途失败）。
     * 客户端必须丢掉已收分片，不得把半张图/半个视频交给上层。
     */
    data class MediaAbort(val gen: Int, val seq: Int, val reason: String?) : ServerEvent()
    data class ServerError(val code: String?, val text: String?, val fatal: Boolean) : ServerEvent()
    data class Pong(val ts: Long?) : ServerEvent()
}

object ServerEvents {
    fun parse(raw: String): ServerEvent? {
        val o = try {
            JSONObject(raw)
        } catch (e: Exception) {
            return null
        }
        return when (o.optString("type", "")) {
            "session.ready" -> ServerEvent.Ready(
                protocol = o.optInt("protocol", 0),
                sessionId = o.optStringOrNull("session_id"),
                asrState = o.optJSONObject("asr")?.optStringOrNull("state"),
                asrProvider = o.optJSONObject("asr")?.optStringOrNull("provider"),
                llmProvider = o.optJSONObject("llm")?.optStringOrNull("provider"),
                llmModel = o.optJSONObject("llm")?.optStringOrNull("model"),
                ttsChain = o.optJSONObject("tts")?.optJSONArray("chain")?.toList() ?: emptyList(),
                bargeMode = o.optJSONObject("client")?.optStringOrNull("barge_mode"),
                bargeInRms = o.optJSONObject("client")?.optFloatOrNull("barge_in_rms"),
                frameMs = o.optJSONObject("client")?.optIntOrNull("frame_ms"),
                bargeKeywords = o.optJSONObject("client")?.optJSONArray("barge_keywords")
                    ?.toList()?.filter { it.isNotBlank() } ?: emptyList(),
                overrideMenu = OverrideCodec.parseMenu(
                    o.optJSONObject("overrides")?.optJSONObject("menu")),
                activeOverrides = OverrideCodec.parseActive(
                    o.optJSONObject("overrides")?.optJSONObject("active")),
                turnFinal = o.optJSONObject("client")?.optBooleanOrNull("turn_final")
            )
            "session.warming" -> ServerEvent.Warming(
                component = o.optStringOrNull("component"),
                state = o.optStringOrNull("state"),
                etaMs = o.optIntOrNull("eta_ms")?.toLong()
            )
            "session.state" -> ServerEvent.State(
                v = o.optString("v", ""),
                sessionId = o.optStringOrNull("session_id")
            )
            "input.transcript" -> ServerEvent.Transcript(
                text = o.optStringOrNull("text"),
                isFinal = o.optBoolean("final", true)
            )
            "response.text.delta" -> ServerEvent.Delta(text = o.optStringOrNull("text"))
            "response.audio.sentence" -> ServerEvent.Sentence(
                i = o.optInt("i", -1),
                text = o.optStringOrNull("text")
            )
            "response.interrupt" -> ServerEvent.Interrupt(
                gen = o.optInt("gen", 0),
                seq = o.optInt("seq", 0),
                source = o.optStringOrNull("source"),
                retainMs = o.optInt("retain_ms", 0)
            )
            "response.text.done" -> ServerEvent.Done(
                text = o.optStringOrNull("text"),
                gen = o.optIntOrNull("gen"),
                seq = o.optIntOrNull("seq"),
                // 仅屏幕排版用；缺省时由上层退回 text
                displayText = o.optStringOrNull("display_text")
            )
            "response.audio.done" -> ServerEvent.TurnFinal(
                gen = o.optInt("gen", 0),
                seq = o.optInt("seq", 0)
            )
            "response.audio.pause" -> ServerEvent.AudioPause(
                gen = o.optInt("gen", 0),
                seq = o.optInt("seq", 0)
            )
            "response.audio.resume" -> ServerEvent.AudioResume(
                gen = o.optInt("gen", 0),
                seq = o.optInt("seq", 0)
            )
            "response.media.abort" -> ServerEvent.MediaAbort(
                gen = o.optInt("gen", 0),
                seq = o.optInt("seq", 0),
                reason = o.optStringOrNull("reason")
            )
            "error" -> ServerEvent.ServerError(
                code = o.optStringOrNull("code"),
                text = o.optStringOrNull("text"),
                fatal = o.optBoolean("fatal", false)
            )
            "pong" -> ServerEvent.Pong(ts = o.optLongOrNull("ts"))
            else -> null
        }
    }

    private fun JSONObject.optStringOrNull(key: String): String? =
        if (has(key) && !isNull(key)) opt(key)?.toString() else null

    private fun JSONObject.optLongOrNull(key: String): Long? =
        if (has(key) && !isNull(key)) optLong(key, 0L) else null

    private fun JSONObject.optIntOrNull(key: String): Int? =
        if (has(key) && !isNull(key)) optInt(key, 0) else null

    private fun JSONObject.optFloatOrNull(key: String): Float? =
        if (has(key) && !isNull(key)) optDouble(key, 0.0).toFloat() else null

    private fun JSONObject.optBooleanOrNull(key: String): Boolean? =
        if (has(key) && !isNull(key)) optBoolean(key, false) else null

    /** `{"llm": ["ark","gateway"]}` → Map。**值只收字符串**，别的类型跳过（脏数据不崩）。 */
    private fun JSONObject.toStringListMap(): Map<String, List<String>> {
        val out = LinkedHashMap<String, List<String>>()
        keys().forEach { k ->
            val arr = optJSONArray(k) ?: return@forEach
            val vals = ArrayList<String>(arr.length())
            for (i in 0 until arr.length()) {
                val v = arr.opt(i)
                if (v is String) vals.add(v)     // 只认字符串：菜单里混进数字/对象就当没有
            }
            if (vals.isNotEmpty()) out[k] = vals
        }
        return out
    }

    /** `{"llm": "ark"}` → Map<String,String>，非字符串值跳过。 */
    private fun JSONObject.toStringMap(): Map<String, String> {
        val out = LinkedHashMap<String, String>()
        keys().forEach { k ->
            val v = opt(k)
            if (v is String) out[k] = v
        }
        return out
    }

    private fun JSONArray.toList(): List<String> {
        val out = ArrayList<String>(length())
        for (i in 0 until length()) out.add(optString(i, ""))
        return out
    }
}

/** C→S 控制消息（spec §5.1）。一期不实现 `text`（服务端也是预留）。 */
object ClientMsgs {
    fun hello(
        acceptAudio: List<String> = listOf("pcm", "mp3"),
        sessionId: String? = null,
        history: List<Pair<String, String>>? = null,
        overrides: Map<String, Any?>? = null
    ): String {
        val o = JSONObject()
            .put("type", "session.hello")
            .put("client", "android")
            .put("protocol", 1)
            .put("accept_audio", JSONArray(acceptAudio))
        // 按连接覆盖（**只影响自己这一路**）：三个槽 llm / asr / tts + barge，
        // 槽参数走 `params`（当前只有 tts 的音色 / llm 的上下文轮数）。值必须来自服务端 ready
        // 下发的菜单；服务端会再校验一遍，越界即丢——客户端永远别自己当真源。
        if (!overrides.isNullOrEmpty()) {
            val ov = JSONObject()
            overrides.forEach { (k, v) ->
                when (v) {
                    is String -> if (v.isNotBlank()) ov.put(k, v)
                    is Map<*, *> -> {
                        // 槽参数是两层：{"params": {"tts": {"speaker": "xiaohe"}}}
                        // 单层（字符串值）与双层（槽 → 参数）都要支持，空值一律不进
                        val nested = JSONObject()
                        v.forEach { (pk, pv) ->
                            when {
                                pk !is String -> Unit
                                pv is String && pv.isNotBlank() -> nested.put(pk, pv)
                                pv is Map<*, *> -> {
                                    val inner = JSONObject()
                                    pv.forEach { (ik, iv) ->
                                        if (ik is String && iv is String && iv.isNotBlank()) {
                                            inner.put(ik, iv)
                                        }
                                    }
                                    if (inner.length() > 0) nested.put(pk, inner)
                                }
                            }
                        }
                        if (nested.length() > 0) ov.put(k, nested)
                    }
                }
            }
            if (ov.length() > 0) o.put("overrides", ov)
        }
        // 会话恢复（可选）：带这两个字段 = 服务端沿用该 id 并把历史灌进 LLM 上下文；
        // 不带 = 老行为，服务端自己生成一个 id、空史。**缺省行为零变化**是硬约束。
        if (!sessionId.isNullOrBlank()) o.put("session_id", sessionId)
        if (!history.isNullOrEmpty()) {
            val arr = JSONArray()
            history.forEach { (role, content) ->
                arr.put(JSONObject().put("role", role).put("content", content))
            }
            o.put("history", arr)
        }
        return o.toString()
    }

    fun bargeIn(): String = JSONObject().put("type", "input.barge_in").toString()
    fun playbackDone(gen: Int): String = JSONObject().put("type", "output.playback_done").put("gen", gen).toString()
    fun flush(): String = JSONObject().put("type", "input.flush").toString()
    fun reset(): String = JSONObject().put("type", "session.reset").toString()
    fun ping(ts: Long): String = JSONObject().put("type", "ping").put("ts", ts).toString()

    /** 打字输入：直接进 LLM（服务端跳过 ASR），语音之外的第二个输入口。 */
    fun text(content: String): String =
        JSONObject().put("type", "input.text").put("content", content).toString()
}
