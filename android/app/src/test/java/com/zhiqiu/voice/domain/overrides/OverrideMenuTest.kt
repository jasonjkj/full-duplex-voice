package com.zhiqiu.voice.domain.overrides

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 槽位模型与对话页状态行的纯函数判定（JVM 可测，零 Android 依赖）。
 *
 * 拍板口径（2026-11-06，2026-11-07 收紧文案）：
 * - 三槽都写，顺序固定 大脑 → 听 → 读；在线只写偏离服务端默认的，全默认 → 空（整行隐藏）。
 * - 离线强制显示（用本地选择 / 菜单默认）；从未连过 → 空。
 * - 状态行只拼**引擎显示名**：不写槽名（大脑 / 听 / 读）、不写括注、不写档位后缀。
 * - 设置页下拉文案（`optionText`）不受影响，括注与档位照旧。
 */
class OverrideMenuTest {

    private val menu = OverrideMenu(
        slots = mapOf(
            "llm" to SlotMenu(default = "gateway", options = listOf("ark", "gateway")),
            "asr" to SlotMenu(default = "sensevoice", options = listOf("sensevoice", "volc")),
            "tts" to SlotMenu(
                default = "edge",
                options = listOf("edge", "volc"),
                params = mapOf(
                    "edge" to listOf(
                        ParamSpec(
                            key = "speaker", label = "音色", kind = "enum",
                            options = listOf("xiaohe", "kefu"), default = "",
                        ),
                    ),
                    "volc" to listOf(
                        ParamSpec(
                            key = "speaker", label = "音色", kind = "enum",
                            options = listOf("kefu", "vv"), default = "kefu",
                            labels = mapOf("kefu" to "客服女声", "vv" to "VV 女声"),
                        ),
                    ),
                ),
                meta = mapOf(
                    "edge" to ProviderMeta(label = "Edge 晓晓", desc = "整句非流式、免费",
                                           tier = "free", tierLabel = "免费"),
                    "volc" to ProviderMeta(label = "火山 seed-tts", desc = "真流式",
                                           tier = "paid", tierLabel = "套餐"),
                ),
            ),
        ),
        barge = listOf("keyword", "energy", "off"),
        bargeLabels = mapOf("keyword" to "关键字", "energy" to "能量", "off" to "关"),
    )

    // ------------------------------------------------ 槽位模型

    @Test
    fun `没选时生效值取服务端默认`() {
        assertEquals("edge", menu.slot("tts").effective(""))
        assertEquals("volc", menu.slot("tts").effective("volc"))
    }

    @Test
    fun `下拉项文案 = 纯名称，不挂档位`() {
        val tts = menu.slot("tts")
        assertEquals("Edge 晓晓", tts.optionText("edge"))
        assertEquals("火山 seed-tts", tts.optionText("volc"))
    }

    @Test
    fun `没给显示名时下拉项回落原始键，不瞎拼`() {
        val slot = SlotMenu(
            default = "gateway",
            options = listOf("gateway"),
            meta = mapOf("gateway" to ProviderMeta(label = "Gateway 知秋")),
        )
        assertEquals("Gateway 知秋", slot.optionText("gateway"))
        assertEquals("unknown", slot.optionText("unknown"))
    }

    @Test
    fun `灰色小字只放 desc 原文，不拼档位也不加前缀`() {
        val tts = menu.slot("tts")
        assertEquals("整句非流式、免费", tts.helperText("edge"))
        assertEquals("真流式", tts.helperText("volc"))
        assertEquals("", tts.helperText("不存在"))
        // 档位字段仍在模型里（服务端事实），但不许再进 UI 文案
        assertEquals("免费", tts.meta["edge"]?.tierLabel)
    }

    @Test
    fun `三槽齐全才算新服务端`() {
        assertTrue(menu.supportsSlots)
        assertTrue(!OverrideMenu(slots = mapOf("llm" to SlotMenu())).supportsSlots)
    }

    @Test
    fun `参数随 provider 变化且互不串味`() {
        val tts = menu.slot("tts")
        assertEquals(listOf("xiaohe", "kefu"), tts.paramsFor("edge").single().options)
        assertEquals(listOf("kefu", "vv"), tts.paramsFor("volc").single().options)
        assertTrue(tts.paramsFor("不存在的引擎").isEmpty())
    }

    @Test
    fun `参数默认值缺省时取第一项（不排序不猜）`() {
        val speaker = menu.slot("tts").param("edge", "speaker")!!
        assertEquals("xiaohe", speaker.effectiveDefault)
        val volc = menu.slot("tts").param("volc", "speaker")!!
        assertEquals("kefu", volc.effectiveDefault)
    }

    @Test
    fun `音色显示名来自服务端，没给就显示原值`() {
        val volc = menu.slot("tts").param("volc", "speaker")!!
        assertEquals("客服女声", volc.labelFor("kefu"))
        assertEquals("xiaohe", menu.slot("tts").param("edge", "speaker")!!.labelFor("xiaohe"))
    }

    @Test
    fun `显示名与描述跟着选中 provider 走`() {
        val tts = menu.slot("tts")
        assertEquals("Edge 晓晓", tts.labelFor("edge"))
        assertEquals("整句非流式、免费", tts.descFor("edge"))
        assertEquals("火山 seed-tts", tts.labelFor("volc"))
        assertEquals("真流式", tts.descFor("volc"))
        assertEquals("", tts.descFor("不存在"))
    }

    // ------------------------------------------------ 状态行（在线）

    @Test
    fun `在线全默认时状态行为空（整行隐藏）`() {
        assertEquals(
            emptyList<SlotValue>(),
            statusValues(
                online = true, active = ActiveOverrides(),
                asrProvider = "sensevoice", menu = menu,
                prefLlm = "", prefAsr = "",
            ),
        )
    }

    @Test
    fun `在线只写偏离默认的槽，顺序大脑到听到读`() {
        val v = statusValues(
            online = true,
            active = ActiveOverrides(slots = mapOf("llm" to "ark", "tts" to "volc")),
            asrProvider = "volc", menu = menu,
            prefLlm = "", prefAsr = "",
        )
        assertEquals(
            listOf(SlotValue("llm", "ark"), SlotValue("asr", "volc"), SlotValue("tts", "volc")),
            v,
        )
    }

    @Test
    fun `在线显式选了默认值也不写`() {
        val v = statusValues(
            online = true,
            active = ActiveOverrides(slots = mapOf("llm" to "gateway")),
            asrProvider = "sensevoice", menu = menu,
            prefLlm = "", prefAsr = "",
        )
        assertEquals(emptyList<SlotValue>(), v)
    }

    @Test
    fun `在线听等于默认时不写`() {
        val v = statusValues(
            online = true, active = ActiveOverrides(),
            asrProvider = "sensevoice", menu = menu,
            prefLlm = "ark", prefAsr = "volc",
        )
        assertEquals(emptyList<SlotValue>(), v)   // 在线只认服务端生效值，不拿本地猜
    }

    @Test
    fun `在线读等于默认时不写`() {
        val v = statusValues(
            online = true,
            active = ActiveOverrides(slots = mapOf("tts" to "edge")),
            asrProvider = null, menu = menu,
            prefLlm = "", prefAsr = "",
        )
        assertEquals(emptyList<SlotValue>(), v)
    }

    // ------------------------------------------------ 状态行（离线）

    @Test
    fun `离线用本地选择强制显示`() {
        val v = statusValues(
            online = false, active = ActiveOverrides(), asrProvider = null,
            menu = menu, prefLlm = "ark", prefAsr = "volc", prefTts = "volc",
        )
        assertEquals(
            listOf(SlotValue("llm", "ark"), SlotValue("asr", "volc"), SlotValue("tts", "volc")),
            v,
        )
    }

    @Test
    fun `离线没选过时落到菜单默认值`() {
        val v = statusValues(
            online = false, active = ActiveOverrides(), asrProvider = null,
            menu = menu, prefLlm = "", prefAsr = "",
        )
        assertEquals(
            listOf(
                SlotValue("llm", "gateway"),
                SlotValue("asr", "sensevoice"),
                SlotValue("tts", "edge"),
            ),
            v,
        )
    }

    @Test
    fun `从未连过时状态行为空`() {
        assertEquals(
            emptyList<SlotValue>(),
            statusValues(
                online = false, active = ActiveOverrides(), asrProvider = null,
                menu = OverrideMenu(), prefLlm = "", prefAsr = "",
            ),
        )
    }

    // ------------------------------------------------ 状态行（文案）

    /** 旧服务端格式：label 里带括注与档位词（新服务端已改成纯名称）。 */
    private fun oldServerMenu() = OverrideMenu(
        slots = mapOf(
            "llm" to SlotMenu(
                default = "gateway", options = listOf("gateway"),
                meta = mapOf("gateway" to ProviderMeta(
                    label = "Gateway 知秋（有记忆）", tier = "local", tierLabel = "自建",
                )),
            ),
            "asr" to SlotMenu(
                default = "whisper", options = listOf("whisper"),
                meta = mapOf("whisper" to ProviderMeta(label = "Whisper（准确优先）", tier = "local")),
            ),
            "tts" to SlotMenu(
                default = "edge", options = listOf("edge"),
                meta = mapOf("edge" to ProviderMeta(
                    label = "Edge 晓晓", tier = "free", tierLabel = "免费",
                )),
            ),
        ),
    )

    @Test
    fun `状态行只拼引擎名：不含槽名、不含括注、不含档位后缀`() {
        val text = slotStatusText(
            listOf(SlotValue("llm", "gateway"), SlotValue("asr", "whisper"), SlotValue("tts", "edge")),
            oldServerMenu(),
            offlineLabel = null,
        )
        assertEquals("Gateway 知秋 · Whisper · Edge 晓晓", text)
        for (banned in listOf("大脑", "听", "读", "（", " · 自建", " · 套餐", " · 免费", " · 本地")) {
            assertFalse("状态行不许出现「$banned」：$text", banned in text)
        }
    }

    @Test
    fun `状态行顺序固定：大脑在前、读在最后，离线追加在末尾`() {
        val text = slotStatusText(
            listOf(SlotValue("llm", "gateway"), SlotValue("asr", "whisper"), SlotValue("tts", "edge")),
            oldServerMenu(),
            offlineLabel = "离线",
        )
        assertEquals("Gateway 知秋 · Whisper · Edge 晓晓 · 离线", text)
        assertTrue(text.indexOf("Gateway") < text.indexOf("Whisper"))
        assertTrue(text.indexOf("Whisper") < text.indexOf("Edge"))
    }

    @Test
    fun `没有槽值时状态行为空串（整行隐藏）`() {
        assertEquals("", slotStatusText(emptyList(), oldServerMenu(), offlineLabel = "离线"))
    }

    @Test
    fun `设置页下拉文案只取 label 原文：不拼档位、不去括注`() {
        val m = oldServerMenu()
        assertEquals("Gateway 知秋（有记忆）", m.slot("llm").labelFor("gateway"))
        // 2026-11-07 合并口径：下拉项 = 纯名称（label 原文），括注与否由服务端 label 决定，客户端不加工；
        // 状态行才用 engineName 去括注 —— 两条链路互不影响。
        assertEquals("Gateway 知秋（有记忆）", m.slot("llm").optionText("gateway"))
        assertEquals("Whisper（准确优先）", m.slot("asr").labelFor("whisper"))
        assertEquals("Whisper（准确优先）", m.slot("asr").optionText("whisper"))
    }
}
