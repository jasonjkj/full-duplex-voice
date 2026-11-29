package com.zhiqiu.voice.data

import android.content.Context
import android.content.SharedPreferences
import com.zhiqiu.voice.BuildConfig
import com.zhiqiu.voice.domain.overrides.OverrideMenu
import com.zhiqiu.voice.protocol.OverrideCodec
import org.json.JSONObject

/**
 * 设置项：`/res/xml` 那种 PreferenceScreen 太重（还要引 androidx.preference），
 * 本项目只有十几项开关，一个 key 文件 + 两页手写布局足够，也更好控制「简化/高级」分层。
 *
 * 分层原则（2026-11-01 主人拍板）：**地址与 token 全部内置**，用户一个字符都不用输；
 * 明面上只有「重连」按钮。IP 变了才到高级区填 `host` 覆盖（留空 = 回内置值）。
 *
 * 2026-11-27 改：内置值**不再写死在代码里**。构建期从 `android/config.yaml`（默认值，入库）
 * 与 `android/config.local.yaml`（本机真值，不入库）读入，注入 `BuildConfig.CLIENT_*`。
 * 默认值就写在 `android/config.yaml` 里（host=`ws://127.0.0.1:8320/ws`、nickname=`朋友`、
 * token 空）；配置里没写才落到 gradle 的 fallback。宁可不连，也不假装连上。
 */
object Prefs {

    const val NAME = "zhiqiu"

    /**
     * 内置服务地址 / token / 称呼：真源在 `android/config.yaml`（见该文件头注释），
     * 这里只做一层转发。`config.local.yaml` 存在时优先，逐机一份、不入库。
     */
    val DEFAULT_HOST: String = BuildConfig.CLIENT_HOST
    val DEFAULT_TOKEN: String = BuildConfig.CLIENT_TOKEN

    // K_HOST / K_TOKEN 现在是**覆盖项**：存了且非空才用，否则回内置默认。
    const val K_HOST = "host"
    const val K_TOKEN = "token"

    /** 称呼：空会话欢迎语用这个；留空 = 默认「朋友」（真名不进库，走 config 或设置页）。 */
    const val K_NICKNAME = "nickname"
    val DEFAULT_NICKNAME: String = BuildConfig.CLIENT_NICKNAME

    /**
     * 与 `AudioChannel.COMM_SPEAKER.key` 对齐；data 层不 import audio 包，避免方向倒置。
     * 2026-11-13 主人拍板：默认改「通话模式 + 强制免提」——外放是常态，
     * `comm` 走系统通话链路才会带上回声消除，否则喇叭声音绕回麦克风会自插话。
     */
    const val DEFAULT_AUDIO_CHANNEL = "comm_speaker"

    // ---- 高级设置 ----
    const val K_AUTO_CONNECT = "adv.auto_connect"     // 打开 App 就自动连
    const val K_AUTO_MIC = "adv.auto_mic"             // ready 后自动开麦
    const val K_TONE = "adv.waiting_tone"             // 思考期「滴-滴」等待提示音
    // 上下文轮数不是本地开关：在「大脑」面板按 provider 声明（ov.params.llm.history_turns）
    // 会话保留条数不开放配置：固定 10 条（见 MainActivity.MAX_SESSIONS）
    const val K_LOW_LATENCY = "adv.low_latency"       // 下行二缓冲 200ms / 400ms
    const val K_WAKE_LOCK = "adv.wake_lock"           // 熄屏保持在线（Doze 下有意义）
    const val K_BACKGROUND_CALL = "adv.background_call" // 后台继续通话（切走 App 不撤麦，默认关）
    const val K_KEEP_SCREEN = "adv.keep_screen"       // 通话中屏幕常亮（默认开）
    const val K_SCREEN_OFF_CALL = "adv.screen_off_call" // 熄屏继续收音（按电源键锁屏不撤麦，默认开）
    const val K_AUDIO_CHANNEL = "adv.audio_channel"   // 音频通道：media / comm / comm_speaker
    const val K_FORCE_AEC = "adv.force_aec"           // 显式启用系统回声消除（默认关）
    const val K_ADVANCED = "adv.expanded"             // 高级区展开状态（一开一关，记忆上次）

    // ---- 按连接覆盖（hello.overrides）：空串 = 用服务端默认值 ----
    const val K_LLM = "ov.llm"                        // 大脑：LLM provider
    const val K_ASR = "ov.asr"                        // 听：ASR provider
    const val K_TTS = "ov.tts"                        // 读：TTS provider

    const val K_PARAMS = "ov.params"                  // 槽参数（JSON：slot → key → value）
    const val K_OV_MENU = "ov.menu"                   // 上次 ready 下发的菜单（JSON 缓存）
    const val K_BARGE_KEYWORDS = "sv.barge_keywords"  // 上次 ready 下发的打断关键词（「、」拼接）

    /** 有槽位选择器的键（与 held 的语义键一一对应）。 */
    val SLOT_KEYS = mapOf("llm" to K_LLM, "asr" to K_ASR, "tts" to K_TTS)

    fun get(ctx: Context): SharedPreferences = ctx.getSharedPreferences(NAME, Context.MODE_PRIVATE)

    // ---- 读取：**全部带默认值**，任何一项读不到都走缺省，不让 App 起不来 ----
    // host/token：存了覆盖值（非空）才用，否则回内置 —— 用户永远不用手输。
    fun host(ctx: Context) =
        get(ctx).getString(K_HOST, null)?.takeIf { it.isNotBlank() } ?: DEFAULT_HOST
    fun token(ctx: Context) =
        get(ctx).getString(K_TOKEN, null)?.takeIf { it.isNotBlank() } ?: DEFAULT_TOKEN

    /** 设置页高级区展示用：当前存的覆盖原文（可能为空串 = 走内置）。 */
    fun hostOverride(ctx: Context) = get(ctx).getString(K_HOST, "") ?: ""
    fun tokenOverride(ctx: Context) = get(ctx).getString(K_TOKEN, "") ?: ""
    fun nickname(ctx: Context) =
        get(ctx).getString(K_NICKNAME, null)?.takeIf { it.isNotBlank() } ?: DEFAULT_NICKNAME
    fun nicknameOverride(ctx: Context) = get(ctx).getString(K_NICKNAME, "") ?: ""
    fun autoConnect(ctx: Context) = get(ctx).getBoolean(K_AUTO_CONNECT, false)
    fun autoMic(ctx: Context) = get(ctx).getBoolean(K_AUTO_MIC, true)
    fun tone(ctx: Context) = get(ctx).getBoolean(K_TONE, true)
    fun lowLatency(ctx: Context) = get(ctx).getBoolean(K_LOW_LATENCY, true)
    fun wakeLock(ctx: Context) = get(ctx).getBoolean(K_WAKE_LOCK, true)
    fun backgroundCall(ctx: Context) = get(ctx).getBoolean(K_BACKGROUND_CALL, false)
    fun keepScreenOn(ctx: Context) = get(ctx).getBoolean(K_KEEP_SCREEN, true)
    fun screenOffCall(ctx: Context) = get(ctx).getBoolean(K_SCREEN_OFF_CALL, true)

    /** 读不到或值损坏都回默认档（`comm_speaker`，见 DEFAULT_AUDIO_CHANNEL）。 */
    fun audioChannel(ctx: Context) =
        get(ctx).getString(K_AUDIO_CHANNEL, DEFAULT_AUDIO_CHANNEL) ?: DEFAULT_AUDIO_CHANNEL
    fun setAudioChannel(ctx: Context, key: String) =
        get(ctx).edit().putString(K_AUDIO_CHANNEL, key).apply()

    /** 2026-11-13 主人拍板：默认开（显式补建系统 AEC）；媒体档下代码会跳过，建了也是空转。 */
    fun forceAec(ctx: Context) = get(ctx).getBoolean(K_FORCE_AEC, true)
    fun advancedExpanded(ctx: Context) = get(ctx).getBoolean(K_ADVANCED, false)
    fun setAdvancedExpanded(ctx: Context, on: Boolean) =
        get(ctx).edit().putBoolean(K_ADVANCED, on).apply()

    // ---- 按连接覆盖：空串 = 不覆盖（服务端 config 说了算）----
    fun slot(ctx: Context, key: String): String {
        val storeKey = SLOT_KEYS[key] ?: return ""
        return get(ctx).getString(storeKey, "") ?: ""
    }

    fun setSlot(ctx: Context, key: String, value: String) {
        val storeKey = SLOT_KEYS[key] ?: return
        get(ctx).edit().putString(storeKey, value.trim()).apply()
    }

    fun llm(ctx: Context) = slot(ctx, "llm")
    fun asr(ctx: Context) = slot(ctx, "asr")
    fun tts(ctx: Context) = slot(ctx, "tts")

    /** 槽参数（「读」的音色、「大脑」的上下文轮数）：返回 slot → key → value。 */
    fun params(ctx: Context): Map<String, Map<String, String>> {
        val raw = get(ctx).getString(K_PARAMS, "") ?: ""
        if (raw.isBlank()) return emptyMap()
        return try {
            val o = JSONObject(raw)
            val out = LinkedHashMap<String, Map<String, String>>()
            o.keys().forEach { slot ->
                val row = o.optJSONObject(slot) ?: return@forEach
                val vals = LinkedHashMap<String, String>()
                row.keys().forEach { k ->
                    row.optString(k, "").takeIf { it.isNotBlank() }?.let { vals[k] = it }
                }
                if (vals.isNotEmpty()) out[slot] = vals
            }
            out
        } catch (e: Exception) {
            emptyMap()   // 缓存坏了当没有，绝不因此崩设置页
        }
    }

    fun param(ctx: Context, slot: String, key: String): String =
        params(ctx)[slot]?.get(key).orEmpty()

    fun setParam(ctx: Context, slot: String, key: String, value: String) {
        val all = params(ctx).toMutableMap()
        val row = (all[slot] ?: emptyMap()).toMutableMap()
        val v = value.trim()
        if (v.isBlank()) row.remove(key) else row[key] = v
        if (row.isEmpty()) all.remove(slot) else all[slot] = row
        val o = JSONObject()
        all.forEach { (s, kv) ->
            val rowObj = JSONObject()
            kv.forEach { (k, pv) -> rowObj.put(k, pv) }
            o.put(s, rowObj)
        }
        get(ctx).edit().putString(K_PARAMS, if (o.length() == 0) "" else o.toString()).apply()
    }

    fun clearSlotParams(ctx: Context, slot: String) {
        val all = params(ctx).toMutableMap()
        all.remove(slot)
        val o = JSONObject()
        all.forEach { (s, kv) ->
            val rowObj = JSONObject()
            kv.forEach { (k, pv) -> rowObj.put(k, pv) }
            o.put(s, rowObj)
        }
        get(ctx).edit().putString(K_PARAMS, if (o.length() == 0) "" else o.toString()).apply()
    }

    /**
     * 组装 `hello.overrides`：**空值不进 map**，服务端收到空 map = 全走 config。
     * 这样「用户没选过」和「用户选了」在协议上就是两回事。
     * 参数按槽嵌套（`params.tts.speaker`），与菜单 schema 同构。
     */
    fun overrides(ctx: Context): Map<String, Any?> {
        val out = LinkedHashMap<String, Any?>()
        listOf("llm", "asr", "tts").forEach { k ->
            slot(ctx, k).takeIf { it.isNotBlank() }?.let { out[k] = it }
        }
        val params = params(ctx)
        if (params.isNotEmpty()) out["params"] = params
        return out
    }

    /**
     * 菜单缓存：真源仍然是服务端 ready 下发，这里只存「上次拿到的那份」。
     * 目的：连不上时（地址错/服务没起）设置页也能显示上次的选项与当前值。
     */
    fun ovMenu(ctx: Context): OverrideMenu {
        val raw = get(ctx).getString(K_OV_MENU, "") ?: ""
        if (raw.isBlank()) return OverrideMenu()
        return try {
            OverrideCodec.parseMenu(JSONObject(raw))
        } catch (e: Exception) {
            OverrideMenu()   // 缓存坏了当没有，绝不因此崩设置页
        }
    }

    fun setOvMenu(ctx: Context, menu: OverrideMenu) {
        get(ctx).edit().putString(K_OV_MENU, OverrideCodec.menuToJson(menu).toString()).apply()
    }

    /**
     * 打断关键词缓存：同 `ov.menu`，**真源仍是服务端 ready**，这里只存「上次拿到的那份」。
     * 目的：没连上（或从没连过）时设置页也能说清「说哪几个词能打断」。
     */
    fun bargeKeywords(ctx: Context): List<String> =
        (get(ctx).getString(K_BARGE_KEYWORDS, "") ?: "")
            .split(KEYWORD_SEP).map { it.trim() }.filter { it.isNotBlank() }

    fun setBargeKeywords(ctx: Context, keywords: List<String>) {
        get(ctx).edit()
            .putString(K_BARGE_KEYWORDS, keywords.map { it.trim() }.filter { it.isNotBlank() }
                .joinToString(KEYWORD_SEP))
            .apply()
    }

    private const val KEYWORD_SEP = "、"
}
