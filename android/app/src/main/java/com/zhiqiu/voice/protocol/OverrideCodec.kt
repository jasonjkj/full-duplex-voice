package com.zhiqiu.voice.protocol

import com.zhiqiu.voice.domain.overrides.ActiveOverrides
import com.zhiqiu.voice.domain.overrides.OverrideMenu
import com.zhiqiu.voice.domain.overrides.ParamSpec
import com.zhiqiu.voice.domain.overrides.ProviderMeta
import com.zhiqiu.voice.domain.overrides.SlotMenu
import org.json.JSONArray
import org.json.JSONObject

/**
 * `ready.overrides` 的 JSON ↔ 模型（唯一实现，Events 与菜单缓存共用）。
 *
 * 服务端契约：
 * ```
 * menu = { "llm": {default, options, params, meta}, "asr": {...}, "tts": {...},
 *          "barge": [...], "barge_labels": {"keyword": "关键字"} }
 * active = { "llm": "...", "asr": "...", "tts": "...", "barge": "...",
 *            "params": { "tts": {"speaker": "..."}, "llm": {"history_turns": "10"} } }
 * ```
 * 只收字符串/数组/对象，脏数据类型跳过（不崩）。
 */
object OverrideCodec {

    fun parseMenu(o: JSONObject?): OverrideMenu {
        if (o == null) return OverrideMenu()
        val slots = LinkedHashMap<String, SlotMenu>()
        for (key in listOf("llm", "asr", "tts")) {
            val s = o.optJSONObject(key) ?: continue
            slots[key] = SlotMenu(
                default = s.optString("default", ""),
                options = s.optStringList("options"),
                params = parseParams(s.optJSONObject("params")),
                meta = parseMeta(s.optJSONObject("meta")),
            )
        }
        return OverrideMenu(
            slots = slots,
            barge = o.optStringList("barge"),
            bargeLabels = o.optJSONObject("barge_labels")?.let { json -> stringMap(json) }.orEmpty(),
        )
    }

    fun parseActive(o: JSONObject?): ActiveOverrides {
        if (o == null) return ActiveOverrides()
        val slots = LinkedHashMap<String, String>()
        for (key in listOf("llm", "asr", "tts", "barge")) {
            o.opt(key)?.let { if (it is String && it.isNotBlank()) slots[key] = it }
        }
        val params = LinkedHashMap<String, Map<String, String>>()
        o.optJSONObject("params")?.let { p ->
            p.keys().forEach { slot ->
                val row = p.optJSONObject(slot) ?: return@forEach
                val vals = LinkedHashMap<String, String>()
                row.keys().forEach { k ->
                    row.opt(k)?.let { if (it is String && it.isNotBlank()) vals[k] = it }
                }
                if (vals.isNotEmpty()) params[slot] = vals
            }
        }
        return ActiveOverrides(slots = slots, params = params)
    }

    fun menuToJson(menu: OverrideMenu): JSONObject {
        val o = JSONObject()
        menu.slots.forEach { (key, slot) ->
            val s = JSONObject()
                .put("default", slot.default)
                .put("options", JSONArray(slot.options))
            val params = JSONObject()
            slot.params.forEach { (provider, specs) ->
                val arr = JSONArray()
                specs.forEach { p ->
                    val spec = JSONObject()
                        .put("key", p.key)
                        .put("label", p.label)
                        .put("kind", p.kind)
                        .put("options", JSONArray(p.options))
                        .put("default", p.default)
                    if (p.labels.isNotEmpty()) spec.put("labels", JSONObject(p.labels))
                    arr.put(spec)
                }
                params.put(provider, arr)
            }
            s.put("params", params)
            val meta = JSONObject()
            slot.meta.forEach { (provider, m) ->
                val mo = JSONObject().put("label", m.label).put("desc", m.desc)
                if (m.tier.isNotBlank()) {
                    mo.put("tier", m.tier).put("tier_label", m.tierLabel)
                }
                meta.put(provider, mo)
            }
            s.put("meta", meta)
            o.put(key, s)
        }
        o.put("barge", JSONArray(menu.barge))
        if (menu.bargeLabels.isNotEmpty()) o.put("barge_labels", JSONObject(menu.bargeLabels))
        return o
    }

    private fun parseParams(o: JSONObject?): Map<String, List<ParamSpec>> {
        if (o == null) return emptyMap()
        val out = LinkedHashMap<String, List<ParamSpec>>()
        o.keys().forEach { provider ->
            val arr = o.optJSONArray(provider) ?: return@forEach
            val specs = ArrayList<ParamSpec>(arr.length())
            for (i in 0 until arr.length()) {
                val p = arr.optJSONObject(i) ?: continue
                val key = p.optString("key", "")
                if (key.isBlank()) continue
                specs.add(ParamSpec(
                    key = key,
                    label = p.optString("label", ""),
                    kind = p.optString("kind", "enum"),
                    options = p.optStringList("options"),
                    default = p.optString("default", ""),
                    labels = p.optJSONObject("labels")?.let { stringMap(it) }.orEmpty(),
                ))
            }
            out[provider] = specs
        }
        return out
    }

    /** `meta.<provider>` → 模型：服务端没给的字段保持空（客户端不脑补）。 */
    private fun parseMeta(o: JSONObject?): Map<String, ProviderMeta> {
        if (o == null) return emptyMap()
        val out = LinkedHashMap<String, ProviderMeta>()
        o.keys().forEach { provider ->
            val m = o.optJSONObject(provider) ?: return@forEach
            out[provider] = ProviderMeta(
                label = m.optString("label", ""),
                desc = m.optString("desc", ""),
                tier = m.optString("tier", ""),
                tierLabel = m.optString("tier_label", ""),
            )
        }
        return out
    }

    private fun stringMap(o: JSONObject): Map<String, String> {
        val out = LinkedHashMap<String, String>()
        o.keys().forEach { k ->
            val v = o.opt(k)
            if (v is String && v.isNotBlank()) out[k] = v
        }
        return out
    }

    private fun JSONObject.optStringList(key: String): List<String> {
        val arr = optJSONArray(key) ?: return emptyList()
        val out = ArrayList<String>(arr.length())
        for (i in 0 until arr.length()) {
            val v = arr.opt(i)
            if (v is String) out.add(v)      // 混进数字/对象就当没有
        }
        return out
    }
}
