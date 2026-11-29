package com.zhiqiu.voice.domain.overrides

/**
 * 服务端分发的「槽位菜单」模型（纯 Kotlin，零 Android 依赖，JVM 可测）。
 *
 * 三个用户可选槽：`llm`（大脑）/ `asr`（听）/ `tts`（读）；`barge`（打断方式）
 * 是「听」面板里的一项。每个槽 = `default` + `options` + **按 provider 自己声明的参数**
 * + 显示名/说明/分类。
 * 客户端不认识任何 provider 名字，只按 [ParamSpec.kind] 渲染；
 * 档位（[ProviderMeta.tier] / [ProviderMeta.tierLabel]）只拼进下拉项文案，不分组。
 */
data class ParamSpec(
    val key: String,
    val label: String = "",
    val kind: String = "enum",
    val options: List<String> = emptyList(),
    val default: String = "",
    /** 选项显示名（服务端下发）；没给就显示原始值（客户端不存文案表）。 */
    val labels: Map<String, String> = emptyMap(),
) {
    /** 该参数实际可用的默认值：服务端没给就用第一项（顺序即服务端顺序）。 */
    val effectiveDefault: String get() = default.ifBlank { options.firstOrNull() ?: "" }

    fun labelFor(value: String): String = labels[value].orEmpty().ifBlank { value }
}

/**
 * 一个 provider 的服务端声明：显示名（label）+ 怎么工作（desc）+ 属于哪档（tier）。
 *
 * 全部来自服务端；客户端不写 provider 名分支、不存文案表。
 * `desc` 为空 = 不显示描述行；`tier` 为空 = 下拉项文案不拼档位词。
 */
data class ProviderMeta(
    val label: String = "",
    val desc: String = "",
    val tier: String = "",
    val tierLabel: String = "",
)

/** 一个槽（大脑 / 听 / 读）的服务端菜单：默认项 + 可选项 + 每个 provider 自己的参数。 */
data class SlotMenu(
    val default: String = "",
    val options: List<String> = emptyList(),
    /** provider → 它声明的参数；没声明 = 该引擎不支持这些参数（整块不显示）。 */
    val params: Map<String, List<ParamSpec>> = emptyMap(),
    /** provider → 能力说明与分类；服务端没声明 = 空。 */
    val meta: Map<String, ProviderMeta> = emptyMap(),
) {
    /** 当前生效的 provider（没选 = 服务端默认）。 */
    fun effective(current: String?): String = current?.takeIf { it.isNotBlank() } ?: default

    /** 该 provider 声明的参数（没声明就是空表 → 参数区整块不渲染）。 */
    fun paramsFor(provider: String?): List<ParamSpec> = params[effective(provider)].orEmpty()

    fun param(provider: String?, key: String): ParamSpec? =
        paramsFor(provider).firstOrNull { it.key == key }

    /** 当前选中 provider 的描述（服务端没给 = 空，界面不显示那一行）。 */
    fun descFor(provider: String?): String = meta[effective(provider)]?.desc.orEmpty()

    /** 显示名（服务端没给 = 原始键）。 */
    fun labelFor(provider: String?): String {
        val key = effective(provider)
        return meta[key]?.label.orEmpty().ifBlank { key }
    }

    /**
     * 下拉项文案 = **纯名称**（2026-11-07 主人收紧口径：`Whisper` 就写 `Whisper`）。
     *
     * 不挂档位、不挂括注：档位与说明都进下拉下方那行灰色小字（见 [helperText]）。
     */
    fun optionText(provider: String): String = labelFor(provider)

    /**
     * 下拉下方那行灰色小字 = **`desc` 原文**（空 = 整行不显示）。
     *
     * 2026-11-07 主人二次收紧：不拼档位、不加前缀、不做任何拼接
     * —— `desc` 本身已经写明「本地自建」「自建 Gateway 网关」这类信息，再挂一次是重复。
     */
    fun helperText(provider: String?): String = meta[effective(provider)]?.desc.orEmpty()
}

data class OverrideMenu(
    val slots: Map<String, SlotMenu> = emptyMap(),
    val barge: List<String> = emptyList(),
    /** 打断方式的显示名（服务端下发）；没给就显示原始值。 */
    val bargeLabels: Map<String, String> = emptyMap(),
) {
    val isEmpty: Boolean get() = slots.isEmpty() && barge.isEmpty()

    fun slot(key: String): SlotMenu = slots[key] ?: SlotMenu()
    fun options(key: String): List<String> = if (key == "barge") barge else slot(key).options
    fun default(key: String): String = slot(key).default

    fun bargeLabel(value: String): String =
        bargeLabels[value].orEmpty().ifBlank { value }

    /** 三槽齐全才算新服务端；缺 `asr`/`tts` = 版本过旧（客户端不探测、不兜底）。 */
    val supportsSlots: Boolean get() = slots.containsKey("llm") &&
        slots.containsKey("asr") && slots.containsKey("tts")
}

/** 本连接实际生效的覆盖（服务端已过滤，非法值不会回来）。 */
data class ActiveOverrides(
    val slots: Map<String, String> = emptyMap(),
    /** slot → 参数键 → 值（`tts` 的音色、`llm` 的上下文轮数）。 */
    val params: Map<String, Map<String, String>> = emptyMap(),
) {
    fun slot(key: String): String = slots[key].orEmpty()
    fun param(slot: String, key: String): String = params[slot]?.get(key).orEmpty()
    val isEmpty: Boolean get() = slots.isEmpty() && params.isEmpty()
}

/**
 * 对话页只读状态行的内容决策（纯函数，JVM 可测）。
 *
 * 规则（2026-11-06 拍板，2026-11-07 收紧）：
 * - 三槽都写：大脑 → 听 → 读（顺序固定，大脑最重要）。
 * - 在线：只写**偏离服务端默认**的那几项；全默认 → 空（整行隐藏）。
 * - 离线：强制显示（用本地选择 / 缓存菜单默认值），由调用方追加「 · 离线」。
 * - 从未连过（无菜单、无本地选择）→ 空（隐藏）。
 * - 文案只拼引擎显示名，槽名与括注一律不写（见 [slotStatusText]）。
 */
data class SlotValue(val slot: String, val value: String)

fun statusValues(
    online: Boolean,
    active: ActiveOverrides,
    asrProvider: String?,
    menu: OverrideMenu,
    prefLlm: String?,
    prefAsr: String?,
    prefTts: String? = null,
): List<SlotValue> {
    if (online) {
        val out = ArrayList<SlotValue>(3)
        // 偏离默认才写：显式选了默认值也不算「偏离」，否则这行会常年挂着一句废话
        active.slot("llm")
            .takeIf { it.isNotBlank() && it != menu.default("llm") }
            ?.let { out.add(SlotValue("llm", it)) }
        val asr = asrProvider.orEmpty()
        if (asr.isNotBlank() && asr != menu.default("asr")) out.add(SlotValue("asr", asr))
        active.slot("tts")
            .takeIf { it.isNotBlank() && it != menu.default("tts") }
            ?.let { out.add(SlotValue("tts", it)) }
        return out
    }
    val llm = prefLlm.orEmpty().ifBlank { menu.default("llm") }
    val asr = prefAsr.orEmpty().ifBlank { menu.default("asr") }
    val tts = prefTts.orEmpty().ifBlank { menu.default("tts") }
    if (llm.isBlank() && asr.isBlank() && tts.isBlank()) return emptyList()
    val out = ArrayList<SlotValue>(3)
    if (llm.isNotBlank()) out.add(SlotValue("llm", llm))
    if (asr.isNotBlank()) out.add(SlotValue("asr", asr))
    if (tts.isNotBlank()) out.add(SlotValue("tts", tts))
    return out
}

/**
 * 引擎显示名：去掉服务端 label 里的括注（「（有记忆）」「（准确优先）」这类），只留名字本身。
 *
 * 只给对话页那行窄条用；**设置页下拉不走这里** —— 那里需要括注与档位说明，一个字都不动。
 */
fun engineName(label: String): String =
    label.replace(Regex("[（(][^）)]*[）)]"), "").trim()

/**
 * 对话页只读状态行的最终文案（纯函数，JVM 可测）。
 *
 * 只拼**引擎显示名**，用「 · 」连接；不写槽名（大脑 / 听 / 读），也不写任何括注 ——
 * 360dp 屏放不下「大脑 Gateway 知秋（有记忆） · 听 Whisper（准确优先）」这种长句。
 * 顺序沿用 [statusValues]（大脑在前，最重要）。离线时追加「 · 离线」由 [offlineLabel] 传入。
 */
fun slotStatusText(values: List<SlotValue>, menu: OverrideMenu, offlineLabel: String?): String {
    if (values.isEmpty()) return ""
    val text = values.joinToString(" · ") { engineName(menu.slot(it.slot).labelFor(it.value)) }
    return if (offlineLabel.isNullOrBlank()) text else "$text · $offlineLabel"
}
