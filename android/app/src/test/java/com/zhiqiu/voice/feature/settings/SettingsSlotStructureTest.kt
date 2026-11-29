package com.zhiqiu.voice.feature.settings

import com.zhiqiu.voice.common.listener.stripComments
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import javax.xml.parsers.DocumentBuilderFactory

/**
 * 设置页的**形态契约**：三槽各自一张独立卡（2026-11-07 展平，无「模型与语音」外壳）、
 * 真下拉框（不是一排单选圆点）、元素顺序固定、字号只有三级、hint 只留短名。
 *
 * ## 为什么要有这条测试（2026-11-06 验收教训）
 * 前两轮都是「单测全绿、形态全错」：先是做成了弹窗，改完又做成一排 RadioGroup 单选，
 * 用户贴图才发现。数据层测试（菜单解析 / 参数读写）永远盖不到长相，必须单独钉形态。
 *
 * ## 覆盖到哪、没覆盖到哪（不假装）
 * 覆盖（静态形态，JVM 读 XML / 源码即可判定）：
 *  - 三张独立槽卡 `cvSlotLlm/Asr/Tts` + 卡内容器 `llSlot*`，全页无 `llSlots` / 「模型与语音」；
 *  - 卡内元素顺序：引擎下拉 → 音色容器 → 参数容器 → 灰色 desc（无槽内标题行）；
 *  - 下拉控件是 `TextInputLayout + MaterialAutoCompleteTextView`，`inputType=none`、
 *    `maxLines=1`、样式继承 `ExposedDropdownMenu`，全仓 UI 源码无 `RadioGroup`/`RadioButton`；
 *  - 字号三级：卡片标题 20sp > 卡内正文/输入 16sp > 辅助文字 12sp（BodySmall）；
 *  - 输入框 hint 只留短名：不含全角括号、不含「留空」，解释在 `app:helperText`；
 *  - 卡片顺序：大脑 → 听 → 读 → 通话 → 高级 → 崩溃；
 *  - 高级区默认收起且展开状态不落盘；槽区增量更新（不整页重建）。
 * 未覆盖（只能真机看，别当已验）：
 *  - **下拉展开态**：`showDropDown()` 弹层长什么样、几行、有没有滚动；
 *  - **点击后是否收起**、选中值是否立刻回填；
 *  - **窄屏/长文案是否遮挡或被截断**；
 *  - **实际像素间距 / 框高**：只能证明代码设了 dp，量不出屏幕上的实际值；
 *  - **浮动标签动画**是否还复播（只能真机录像看）。
 * 这些 JVM 单测都做不到：工程没有 Robolectric（`app/build.gradle` 只有 junit + json），
 * 不能实例化 Material 控件，也不能点。
 */
class SettingsSlotStructureTest {

    // ------------------------------------------------------------ 路径定位

    private val module: File = findModuleRoot()

    /** 从 `user.dir` 逐级向上找 `app/`（或 `android/app/`），找不到就红（绝不静默扫空集）。 */
    private fun findModuleRoot(): File {
        val start = File(System.getProperty("user.dir") ?: ".").absoluteFile
        val anchors = generateSequence(start) { it.parentFile }.distinct()
        val tried = mutableListOf<String>()
        for (anchor in anchors) {
            for (rel in listOf("app/src/main", "android/app/src/main")) {
                val candidate = File(anchor, rel)
                tried.add(candidate.path)
                // candidate = <module>/src/main；上两级才是模块根（app / android/app）
                if (candidate.isDirectory) return candidate.parentFile!!.parentFile!!
            }
        }
        error(
            "找不到 Android app 模块根（user.dir=${System.getProperty("user.dir")}）；已尝试：\n" +
                tried.joinToString("\n")
        )
    }

    private val layoutDir: File get() = File(module, "src/main/res/layout")
    private val settingsSrcDir: File get() = File(module, "src/main/java/com/zhiqiu/voice/feature/settings")

    private fun layout(name: String): File = File(layoutDir, name).also {
        assertTrue("缺少布局：${it.path}", it.isFile)
    }

    private fun src(name: String): String =
        File(settingsSrcDir, name).also {
            assertTrue("缺少源码：${it.path}", it.isFile)
        }.readText()

    // ------------------------------------------------------------ XML 工具

    /** 按文档顺序（深度优先）收集所有元素的 `android:id`（无 id 的跳过）。 */
    private fun elementIds(file: File): List<String> {
        val doc = DocumentBuilderFactory.newInstance().newDocumentBuilder().parse(file)
        val out = ArrayList<String>()
        fun walk(n: org.w3c.dom.Node) {
            if (n is org.w3c.dom.Element) {
                val id = n.getAttribute("android:id").removePrefix("@+id/").removePrefix("@id/")
                if (id.isNotBlank()) out += id
                val kids = n.childNodes
                for (i in 0 until kids.length) walk(kids.item(i))
            }
        }
        walk(doc.documentElement)
        return out
    }

    /** 文档顺序里 `a` 必须在 `b` 之前（找不到就红）。 */
    private fun assertBefore(ids: List<String>, a: String, b: String) {
        val ia = ids.indexOf(a)
        val ib = ids.indexOf(b)
        assertTrue("布局里找不到 `$a`：$ids", ia >= 0)
        assertTrue("布局里找不到 `$b`：$ids", ib >= 0)
        assertTrue("顺序错了：`$a` 必须在 `$b` 之前，实际 $ids", ia < ib)
    }

    private fun stringsXml(): String = File(module, "src/main/res/values/strings.xml").readText()

    private fun themesXml(): String = File(module, "src/main/res/values/themes.xml").readText()

    /** 去掉 XML 注释再判内容：注释里常拿被禁的写法当反例说明，别让它假红。 */
    private fun xmlWithoutComments(name: String): String =
        layout(name).readText().replace(Regex("<!--.*?-->", RegexOption.DOT_MATCHES_ALL), "")

    /** 取某个 id 元素的属性值（找不到元素或属性为空都返回 null）。 */
    private fun attr(file: File, id: String, name: String): String? {
        val doc = DocumentBuilderFactory.newInstance().newDocumentBuilder().parse(file)
        var hit: String? = null
        fun walk(n: org.w3c.dom.Node) {
            if (hit != null) return
            if (n is org.w3c.dom.Element) {
                val eid = n.getAttribute("android:id").removePrefix("@+id/").removePrefix("@id/")
                if (eid == id) {
                    hit = n.getAttribute(name).ifBlank { null }
                    return
                }
                val kids = n.childNodes
                for (i in 0 until kids.length) walk(kids.item(i))
            }
        }
        walk(doc.documentElement)
        return hit
    }

    /** 源码里的一行会被 ktlint/IDE 重排或换行，钉语义用正则，不钉整行字面量。 */
    private fun assertMatches(haystack: String, regex: String, msg: String) {
        assertTrue("$msg（正则：$regex）", Regex(regex).containsMatchIn(haystack))
    }

    private val cardTag = "com.google.android.material.card.MaterialCardView"

    /** 每张 MaterialCardView（文档顺序）里包含的 `id:<id>` 与 `text:<android:text>`。 */
    private fun cardsContent(file: File): List<List<String>> {
        val doc = DocumentBuilderFactory.newInstance().newDocumentBuilder().parse(file)
        val out = ArrayList<List<String>>()
        fun inside(root: org.w3c.dom.Element): List<String> {
            val items = ArrayList<String>()
            fun walk(n: org.w3c.dom.Node) {
                if (n is org.w3c.dom.Element) {
                    val id = n.getAttribute("android:id").removePrefix("@+id/").removePrefix("@id/")
                    if (id.isNotBlank()) items += "id:$id"
                    val text = n.getAttribute("android:text")
                    if (text.isNotBlank()) items += "text:$text"
                    val kids = n.childNodes
                    for (i in 0 until kids.length) walk(kids.item(i))
                }
            }
            walk(root)
            return items
        }
        fun walk(n: org.w3c.dom.Node) {
            if (n is org.w3c.dom.Element) {
                if (n.tagName == cardTag) out += inside(n)
                val kids = n.childNodes
                for (i in 0 until kids.length) walk(kids.item(i))
            }
        }
        walk(doc.documentElement)
        return out
    }

    /** `@string/xxx` → 实际文案（找不到就红，绝不返回空串蒙混）。 */
    private fun stringValue(ref: String): String {
        val name = ref.removePrefix("@string/")
        val hit = Regex("<string name=\"${Regex.escape(name)}\">(.*?)</string>", RegexOption.DOT_MATCHES_ALL)
            .find(stringsXml())
        assertTrue("strings.xml 里找不到 $name", hit != null)
        return hit!!.groupValues[1]
    }

    /** 从 style 定义里取 `android:textSize`（如 `20sp` → 20）。 */
    private fun styleSp(styleName: String): Int {
        val body = Regex(
            "<style name=\"${Regex.escape(styleName)}\"[^>]*>(.*?)</style>",
            RegexOption.DOT_MATCHES_ALL,
        ).find(themesXml())
        assertTrue("themes.xml 里找不到样式 $styleName", body != null)
        val sp = Regex("<item name=\"android:textSize\">(\\d+)sp</item>").find(body!!.groupValues[1])
        assertTrue("样式 $styleName 没有显式 textSize", sp != null)
        return sp!!.groupValues[1].toInt()
    }

    private fun spOf(value: String?): Int {
        assertTrue("不是 sp 值：$value", value != null && value.endsWith("sp"))
        return value!!.removeSuffix("sp").toInt()
    }

    // ------------------------------------------------------------ 形态：三槽各自一张独立卡

    @Test
    fun `三个槽各自一张独立卡且全页没有模型与语音外壳`() {
        val page = layout("page_settings.xml").readText()
        // 三张独立卡 + 各自的内容容器（2026-11-07 展平）
        listOf("cvSlotLlm", "cvSlotAsr", "cvSlotTts").forEach {
            assertTrue("设置页必须有独立槽卡 $it", page.contains("@+id/$it"))
        }
        listOf("llSlotLlm", "llSlotAsr", "llSlotTts").forEach {
            assertTrue("设置页必须有槽内容器 $it", page.contains("@+id/$it"))
        }
        assertFalse("公共容器 llSlots 必须删除（否则又变回一个外层壳）", page.contains("@+id/llSlots"))
        assertFalse("「模型与语音」外壳必须删除", page.contains("@string/set_section_model_voice"))
        assertFalse("废弃文案 set_section_model_voice 仍在", stringsXml().contains("name=\"set_section_model_voice\""))

        // 每张槽卡只装自己：卡标题 + 自己的容器
        val cards = cardsContent(layout("page_settings.xml"))
        listOf("Llm" to "set_slot_brain", "Asr" to "set_slot_listen", "Tts" to "set_slot_read")
            .forEach { (suffix, title) ->
                val hit = cards.filter { "id:llSlot$suffix" in it }
                assertEquals("llSlot$suffix 必须且只能在一张卡里", 1, hit.size)
                assertTrue("槽卡 $suffix 的标题必须是 @string/$title", "text:@string/$title" in hit[0])
            }

        listOf("rowBrain", "rowListen", "rowSpeak").forEach {
            assertFalse("旧的索引行 $it 必须删掉（否则又变回「点行开弹窗」）", page.contains("@+id/$it"))
        }
        assertFalse("设置页不许引用弹窗布局", page.contains("dialog_slot"))

        val binder = stripComments(src("SettingsBinder.kt"))
        assertMatches(
            binder,
            """slotOrder\s*=\s*listOf\(\s*"llm"\s*,\s*"asr"\s*,\s*"tts"\s*,?\s*\)""",
            "三槽顺序必须在一处声明",
        )
        assertTrue("三槽必须循环同一模板", binder.contains("slotOrder.forEach"))
        assertTrue("必须构造同一个 SlotPanel 模板", binder.contains("SlotPanel("))
        assertFalse("旧的弹窗入口必须删掉", binder.contains("openSlot("))
        assertFalse("Binder 不许再碰 llSlots", binder.contains("llSlots"))
    }

    @Test
    fun `设置页与槽块源码里没有弹窗 API`() {
        val dialogApi = Regex(
            "\\b(AlertDialog|MaterialAlertDialogBuilder|DialogFragment|BottomSheetDialog|PopupWindow|DatePickerDialog|TimePickerDialog)\\b"
        )
        val problems = ArrayList<String>()
        (settingsSrcDir.listFiles() ?: emptyArray())
            .filter { it.isFile && it.name.endsWith(".kt") }
            .forEach { f ->
                val text = stripComments(f.readText())
                dialogApi.findAll(text).forEach { m ->
                    problems += "${f.name}：${m.value}"
                }
            }
        assertEquals("槽面板必须是页面内的块，不许弹窗：\n" + problems.joinToString("\n"), emptyList<String>(), problems)
    }

    @Test
    fun `没有只属于弹窗的关闭控件`() {
        val block = layout("block_slot.xml").readText()
        assertFalse("槽块里不许有「关闭」文案", block.contains("@string/slot_panel_close"))
        assertFalse("槽块里不许有关闭按钮 id", Regex("@\\+id/(btn|tv|iv)?(Close|close)", RegexOption.IGNORE_CASE).containsMatchIn(block))

        assertFalse("slot_panel_close 已无引用，必须删掉", stringsXml().contains("slot_panel_close"))

        val binder = stripComments(src("SettingsBinder.kt"))
        listOf("setNegativeButton", "setPositiveButton", "setNeutralButton").forEach {
            assertFalse("弹窗按钮 API 仍在：$it", binder.contains(it))
        }
    }

    // ------------------------------------------------------------ 真下拉框：不是 RadioGroup

    @Test
    fun `引擎选择是真下拉框而不是一排单选圆点`() {
        val block = layout("block_slot.xml").readText()
        assertTrue("槽块必须用 MaterialAutoCompleteTextView 做下拉", block.contains("MaterialAutoCompleteTextView"))
        assertTrue("槽块必须用 TextInputLayout 包住下拉", block.contains("com.google.android.material.textfield.TextInputLayout"))
        assertTrue("引擎下拉必须有 id ddProvider", block.contains("@+id/ddProvider"))
        assertFalse("槽块不许再出现 RadioGroup", block.contains("RadioGroup"))
        assertFalse("槽块不许再出现 RadioButton", block.contains("RadioButton"))

        val field = layout("field_dropdown.xml").readText()
        assertTrue("参数下拉模板也用 MaterialAutoCompleteTextView", field.contains("MaterialAutoCompleteTextView"))

        val panel = stripComments(src("SlotPanel.kt"))
        assertFalse("SlotPanel 不许再渲染 RadioGroup", panel.contains("RadioGroup"))
        assertFalse("SlotPanel 不许再渲染 RadioButton", panel.contains("RadioButton"))
        assertTrue("下拉必须点一下展开", panel.contains("showDropDown()"))
        assertTrue("下拉必须有适配器", panel.contains("setAdapter("))
        assertFalse("不许按 tier 分成多个组（ProviderGroup 分组渲染已删除）", panel.contains("menu.groups("))
    }

    @Test
    fun `下拉是带箭头的 ExposedDropdown 且关闭态只占一行`() {
        val block = layout("block_slot.xml")
        assertEquals(
            "引擎下拉必须关掉键盘输入（inputType=none），否则点开是输入法不是列表",
            "none",
            attr(block, "ddProvider", "android:inputType"),
        )
        assertEquals(
            "关闭态必须只占一行（长文案不许把块撑成两行）",
            "1",
            attr(block, "ddProvider", "android:maxLines"),
        )
        assertEquals(
            "引擎下拉必须套统一的 ZhiqiuDropdown 样式",
            "@style/ZhiqiuDropdown",
            attr(block, "tilProvider", "style"),
        )
        assertEquals(
            "下拉正文 16sp（三级字号里的「卡内正文」档）",
            "16sp",
            attr(block, "ddProvider", "android:textSize"),
        )
        assertTrue(
            "ZhiqiuDropdown 必须继承 ExposedDropdownMenu（右侧展开箭头）",
            themesXml().contains(
                "parent=\"Widget.Material3.TextInputLayout.OutlinedBox.ExposedDropdownMenu\""
            ),
        )
        assertTrue(
            "ZhiqiuDropdown 框高必须收到 48dp（M3 缺省约 56dp 偏高，真机反馈「框太高」）",
            themesXml().contains("<item name=\"android:minHeight\">48dp</item>"),
        )
        assertEquals(
            "下拉正文的上下 padding 必须是紧凑档 8dp（13dp 在大字号下会撑到 55dp）",
            "8dp",
            attr(block, "ddProvider", "android:paddingVertical"),
        )
        val panel = stripComments(src("SlotPanel.kt"))
        assertTrue("下拉行必须用 item_dropdown 模板（左右留白、单行省略）", panel.contains("R.layout.item_dropdown"))

        val field = layout("field_dropdown.xml")
        assertEquals("参数下拉同样不许唤起输入法", "none", attr(field, "ddField", "android:inputType"))
        assertEquals("参数下拉关闭态同样只占一行", "1", attr(field, "ddField", "android:maxLines"))
    }

    @Test
    fun `输入框高度由子控件 minHeight 48dp 兜住`() {
        val page = layout("page_settings.xml")
        listOf("edtNickname", "edtHostOverride", "edtTokenOverride").forEach {
            assertEquals(
                "$it 的高度必须写在子控件 minHeight 上，否则大字号会把它撑到 55dp",
                "48dp",
                attr(page, it, "android:minHeight"),
            )
            assertEquals("$it 的 paddingVertical 只作呼吸", "8dp", attr(page, it, "android:paddingVertical"))
        }
        assertEquals(
            "引擎下拉同样由子控件兜高度",
            "48dp",
            attr(layout("block_slot.xml"), "ddProvider", "android:minHeight"),
        )
        assertEquals(
            "参数下拉同样由子控件兜高度",
            "48dp",
            attr(layout("field_dropdown.xml"), "ddField", "android:minHeight"),
        )
    }

    @Test
    fun `参数下拉的间距在代码里给而不是写在 XML 根节点`() {
        val panel = stripComments(src("SlotPanel.kt"))
        // root == null 的 inflate 不生成 LayoutParams，XML 根节点上的 layout_marginTop 会被丢弃
        // （2026-11-06 独立审查 M1：音色/轮数/打断下拉与上方控件零间距）。
        assertTrue(
            "参数下拉仍是 root==null 的 inflate（因此必须显式补 LayoutParams）",
            panel.contains("inflate(R.layout.field_dropdown, null, false)"),
        )
        assertTrue("间距必须在代码里显式设 LayoutParams", panel.contains("view.layoutParams = LinearLayout.LayoutParams("))
        assertTrue("间距必须设 topMargin", panel.contains("topMargin = dp(FIELD_GAP_DP)"))
        assertTrue("间距必须是 4 的倍数（8dp）", panel.contains("FIELD_GAP_DP = 8"))
        assertFalse(
            "间距不许再写在 XML 根节点（会被 inflate 丢掉，是 M1 的成因）",
            xmlWithoutComments("field_dropdown.xml").contains("layout_marginTop"),
        )
    }

    @Test
    fun `参数只在选中的 provider 声明时出现`() {
        val panel = stripComments(src("SlotPanel.kt"))
        assertTrue("参数必须按当前 provider 的声明取", panel.contains("menu.paramsFor(provider)"))
        assertTrue("没声明的参数不渲染（按声明表遍历，不铺固定控件）", panel.contains("specs.filter"))
        assertFalse("客户端不许硬编码服务端参数键（如 history_turns）", panel.contains("history_turns"))
        assertFalse("布局里也不许硬编码参数键", layout("block_slot.xml").readText().contains("history_turns"))
    }

    // ------------------------------------------------------------ 顺序：下拉 → 音色 → 参数 → 灰色 desc

    @Test
    fun `槽卡内元素顺序固定为下拉音色参数灰色描述`() {
        val ids = elementIds(layout("block_slot.xml"))
        assertBefore(ids, "tilProvider", "llVoice")     // 音色在引擎下拉之后
        assertBefore(ids, "llVoice", "llParams")        // 其余参数在音色之后
        assertBefore(ids, "llParams", "tvProviderDesc") // 灰色 desc 放最后
        assertFalse("槽内不许再有标题行（卡标题已承担）", ids.contains("tvSlotTitle"))
    }

    @Test
    fun `三个槽的卡标题都写清中英文全名`() {
        val page = layout("page_settings.xml").readText()
        listOf("set_slot_brain", "set_slot_listen", "set_slot_read").forEach {
            assertTrue("槽卡标题必须引用 @string/$it", page.contains("@string/$it"))
        }
        val strings = stringsXml()
        assertTrue("大脑标题：大脑 · 语言模型（LLM）", strings.contains("大脑 · 语言模型（LLM）"))
        assertTrue("听标题：听 · 语音识别（ASR）", strings.contains("听 · 语音识别（ASR）"))
        assertTrue("读标题：读 · 语音合成（TTS）", strings.contains("读 · 语音合成（TTS）"))

        val binder = stripComments(src("SettingsBinder.kt"))
        assertMatches(
            binder,
            """slotOrder\s*=\s*listOf\(\s*"llm"\s*,\s*"asr"\s*,\s*"tts"\s*,?\s*\)""",
            "三槽顺序固定为 llm → asr → tts",
        )
    }

    // ------------------------------------------------------------ 字号：只有三级

    @Test
    fun `字号只有三级且卡片标题必须大于卡内正文`() {
        // 卡片标题 20sp（统一走 ZhiqiuCardTitle，不再逐张手写）
        assertEquals("卡片标题必须 20sp", 20, styleSp("ZhiqiuCardTitle"))
        val page = layout("page_settings.xml").readText()
        val titleCount = Regex("style=\"@style/ZhiqiuCardTitle\"").findAll(page).count()
        assertEquals("七张卡（连接/麦克风/大脑/听/读/配置信息/崩溃）的标题都要走同一档", 7, titleCount)

        // 卡内正文 / 输入框 16sp
        listOf("edtNickname", "edtHostOverride", "edtTokenOverride").forEach {
            assertEquals("输入框正文必须 16sp：$it", "16sp", attr(layout("page_settings.xml"), it, "android:textSize"))
        }
        assertTrue(
            "开关行正文必须 16sp（BodyLarge）",
            themesXml().contains("<item name=\"android:textAppearance\">@style/TextAppearance.Material3.BodyLarge</item>"),
        )

        // 辅助文字 12sp（BodySmall）
        assertEquals(
            "灰色 desc 必须 12sp（BodySmall）",
            "@style/TextAppearance.Material3.BodySmall",
            attr(layout("block_slot.xml"), "tvProviderDesc", "android:textAppearance"),
        )

        // 层级不能反：卡片标题 > 卡内正文；槽标题（旧的 18sp 覆盖）不许回来
        val bodySp = spOf(attr(layout("page_settings.xml"), "edtNickname", "android:textSize"))
        assertTrue("卡片标题(${styleSp("ZhiqiuCardTitle")}sp) 必须大于卡内正文(${bodySp}sp)", styleSp("ZhiqiuCardTitle") > bodySp)
        assertFalse("block_slot 不许再显式写字号（18sp 槽标题已删）", layout("block_slot.xml").readText().contains("android:textSize=\"18sp\""))
        assertFalse("全页不许再有 18sp 字号", page.contains("android:textSize=\"18sp\""))
    }

    @Test
    fun `输入框 hint 只留短名且解释进 helperText`() {
        val page = layout("page_settings.xml").readText()
        val hints = listOf("set_nickname_override", "set_host_override", "set_token_override")
        hints.forEach { name ->
            val text = stringValue("@string/$name")
            assertFalse("hint「$text」不许带全角括号", text.contains("（"))
            assertFalse("hint「$text」不许再写「留空」解释", text.contains("留空"))
            assertTrue("hint 只留短词（≤6 字）：$text", text.length <= 6)
        }
        assertEquals("三个输入框都必须有 app:helperText", 3, Regex("app:helperText=").findAll(page).count())
        listOf("set_nickname_helper", "set_host_helper", "set_token_helper").forEach {
            assertTrue("helperText @string/$it 必须存在且写明「留空」", stringValue("@string/$it").contains("留空"))
        }
    }

    // ------------------------------------------------------------ 卡片顺序 / 连接与麦克风拆分

    @Test
    fun `卡片顺序为连接麦克风大脑听读高级配置信息崩溃`() {
        val ids = elementIds(layout("page_settings.xml"))
        assertBefore(ids, "tvServerOutdated", "cvConnect")
        assertBefore(ids, "cvConnect", "cvMic")
        assertBefore(ids, "cvMic", "cvSlotLlm")
        assertBefore(ids, "cvSlotLlm", "cvSlotAsr")
        assertBefore(ids, "cvSlotAsr", "cvSlotTts")
        assertBefore(ids, "cvSlotTts", "swAdvanced")
        assertBefore(ids, "swAdvanced", "llAdvanced")
        assertBefore(ids, "llAdvanced", "cvConfig")
        assertBefore(ids, "cvConfig", "cvCrash")

        val cards = cardsContent(layout("page_settings.xml"))

        // 连接 = 只装链路：重连 / 断开 / 自动连，不许混进麦克风
        val connect = cards.filter { "id:cvConnect" in it }
        assertEquals("cvConnect 必须且只能是一张卡", 1, connect.size)
        listOf("vConnDot", "btnReconnect", "btnDisconnect", "swAutoConnect").forEach {
            assertTrue("连接卡里必须有 $it", "id:$it" in connect[0])
        }
        assertFalse("麦克风控件不许混进连接卡", "id:swMic" in connect[0])

        // 麦克风 = 占用状态 + 开关 + 自动连麦 + 后台继续通话
        val mic = cards.filter { "id:cvMic" in it }
        assertEquals("cvMic 必须且只能是一张卡", 1, mic.size)
        listOf("vMicDot", "swMic", "swAutoMic", "swBackgroundCall", "swKeepScreen", "swScreenOffCall").forEach {
            assertTrue("麦克风卡里必须有 $it", "id:$it" in mic[0])
        }
        assertFalse("连接控件不许混进麦克风卡", "id:btnReconnect" in mic[0])

        // 读卡 = 槽容器 + 低延迟播放（播出端归「读」）
        val tts = cards.filter { "id:cvSlotTts" in it }
        assertEquals("cvSlotTts 必须且只能是一张卡", 1, tts.size)
        assertTrue("读卡里必须有 llSlotTts", "id:llSlotTts" in tts[0])
        assertTrue("读卡里必须有低延迟播放", "id:swLowLatency" in tts[0])

        // 播放卡已删：提示音归高级区、低延迟归读卡
        assertTrue("不许再有播放卡 cvCall", cards.none { "id:cvCall" in it })
        assertFalse(
            "页面不许再有「播放」分段标题",
            layout("page_settings.xml").readText().contains("@string/set_section_playback"),
        )

        // 高级区不是卡：裸开关 + 三个输入框 + 等待提示音；诊断不再铺在界面上
        val page = layout("page_settings.xml").readText()
        assertFalse("高级区不许再套卡片 cvAdvanced", cards.any { "id:cvAdvanced" in it })
        listOf("edtNickname", "edtHostOverride", "edtTokenOverride", "swTone").forEach {
            assertTrue("高级区里必须有 $it", page.contains("@+id/$it"))
        }
        assertFalse("诊断原文不许再铺在设置页", page.contains("@+id/tvDiagMeta"))
        assertFalse("诊断耗时不铺在设置页", page.contains("@+id/tvDiagTiming"))

        // 配置信息卡 = 当前版本 + 检查更新 + 复制配置
        val config = cards.filter { "id:cvConfig" in it }
        assertEquals("cvConfig 必须且只能是一张卡", 1, config.size)
        listOf("tvAppVersion", "btnCheckUpdate", "btnCopyConfig").forEach {
            assertTrue("配置信息卡里必须有 $it", "id:$it" in config[0])
        }
    }

    @Test
    fun `高级区用开关且展开状态落盘`() {
        val page = layout("page_settings.xml").readText()
        assertTrue("高级区必须有开关 swAdvanced", page.contains("@+id/swAdvanced"))
        assertFalse("高级区不许再用可点标题行 rowAdvanced", page.contains("@+id/rowAdvanced"))
        assertFalse("高级区不许再用 chevron", page.contains("@drawable/ic_expand_more"))

        val binder = stripComments(src("SettingsBinder.kt"))
        assertTrue("进页按上次状态恢复", binder.contains("Prefs.advancedExpanded(ctx)"))
        assertTrue("开关切换落盘", binder.contains("Prefs.setAdvancedExpanded(ctx, on)"))
        assertFalse("点标题行展开已删", binder.contains("b.rowAdvanced.setOnClickListener"))

        val prefs = File(module, "src/main/java/com/zhiqiu/voice/data/Prefs.kt").readText()
        assertTrue("Prefs 必须记住展开状态", prefs.contains("K_ADVANCED"))
        assertTrue("缺省收起", prefs.contains("getBoolean(K_ADVANCED, false)"))
    }

    // ------------------------------------------------------------ 增量更新

    @Test
    fun `改一项覆盖只重建被改的那一个槽`() {
        val binder = stripComments(src("SettingsBinder.kt"))
        assertTrue("换 provider 只重建单个槽", binder.contains("rebuildSlot(slot)"))
        assertTrue("改参数只就地更新那一行", binder.contains(".applyParam(key, value)"))
        assertFalse("打断档位已固定，不许再有下拉落盘链路", binder.contains("applyBarge"))
        assertTrue("单槽重建只清空该槽自己的容器", binder.contains("box.removeAllViews()"))
        assertTrue("ready 回显签名一致就不重建", binder.contains("syncSlotsIfChanged"))
        assertTrue("只重建**该槽卡**，不动整页", binder.contains("slotContainer("))
        assertFalse("不许再整片清空槽区", binder.contains("llSlots"))
    }

    @Test
    fun `音色只在读槽且 provider 声明时才出现`() {
        val panel = stripComments(src("SlotPanel.kt"))
        assertTrue("音色必须按 speaker 参数取，不能客户端写死", panel.contains("it.key == SPEAKER"))
        assertMatches(
            panel,
            """slot\s*==\s*"tts"\s*&&\s*voice\s*!=\s*null""",
            "音色只在 tts 槽渲染",
        )
        assertTrue("音色容器在参数容器之前", layout("block_slot.xml").readText().let { block ->
            block.indexOf("@+id/llVoice") < block.indexOf("@+id/llParams")
        })
    }

    @Test
    fun `下拉项文案是纯名称且灰色小字只放 desc`() {
        val panel = stripComments(src("SlotPanel.kt"))
        assertTrue("引擎下拉项必须用 menu.optionText（纯名称）", panel.contains("menu.optionText("))
        assertTrue("灰色小字必须用 menu.helperText", panel.contains("menu.helperText("))
        assertFalse("客户端不许自己拼「付费 / 本地」这种档位词", panel.contains("\"付费\""))
        assertFalse("客户端不许自己拼「本地」档位词", panel.contains("\"本地\""))
        assertFalse("灰色小字不许再拼档位（tierLabel 只进菜单模型，不进 UI）", panel.contains("tierLabel"))
        assertFalse("旧的「描述」小标题必须删掉", stringsXml().contains("name=\"slot_panel_desc\""))
    }

    // ------------------------------------------------------------ 「本机覆盖」面板已删

    @Test
    fun `设置页没有本机覆盖面板`() {
        val page = layout("page_settings.xml").readText()
        assertFalse("不许再引用「本连接覆盖」标题", page.contains("set_section_override"))
        assertFalse("不许再有覆盖提示行 tvOvHint", page.contains("tvOvHint"))

        val strings = stringsXml()
        listOf("set_section_override", "set_section_override_desc", "ov_hint_online", "ov_hint_offline", "ov_hint_cached").forEach {
            assertFalse("废弃文案仍在：$it", strings.contains("name=\"$it\""))
        }

        val binder = stripComments(src("SettingsBinder.kt"))
        assertFalse("Binder 不许再写 tvOvHint", binder.contains("tvOvHint"))
        assertFalse("Binder 不许再拼离线/缓存提示", binder.contains("R.string.ov_hint"))
    }

    // ------------------------------------------------------------ 空 options：卡不消失

    @Test
    fun `已下发但 options 为空的槽不静默消失`() {
        val binder = stripComments(src("SettingsBinder.kt"))
        assertFalse(
            "不许因为 options 为空就跳过整张卡（服务端可能只提供一个固定实现）",
            binder.contains("if (slotMenu.options.isEmpty()) return@forEach")
        )
        assertTrue(
            "必须区分「槽已下发但无选项」与「老服务端未下发该槽」",
            binder.contains("menu.slots.containsKey(slot)")
        )
        assertTrue("未下发的槽只收起它自己那张卡", binder.contains("slotCard(slot)?.visibility"))

        val panel = stripComments(src("SlotPanel.kt"))
        assertTrue(
            "空选项要有说明行，而不是留白",
            panel.contains("R.string.slot_fixed_note") || panel.contains("R.string.slot_no_options")
        )
        assertTrue("空选项时下拉禁用并显示说明", panel.contains("ddProvider.isEnabled = false"))
    }

    // ------------------------------------------------------------ 选中态：单一状态源

    @Test
    fun `引擎选中态只有一份来源`() {
        val panel = stripComments(src("SlotPanel.kt"))
        val source = File(module, "src/main/java/com/zhiqiu/voice/domain/overrides/SingleChoice.kt")
        assertTrue("SingleChoice 必须存在：${source.path}", source.isFile)
        assertTrue("引擎下拉初值必须走 SingleChoice", panel.contains("SingleChoice(menu.options"))
        assertTrue("参数下拉初值也必须走 SingleChoice", panel.contains("SingleChoice(") && panel.contains("spec.options"))
        assertFalse("打断不再有档位下拉（固定自动档）", panel.contains("bargeValues"))
        assertTrue("「听」槽必须留一行打断说明", panel.contains("R.string.set_barge_hint_keyword"))
        assertFalse(
            "SlotPanel 不许自己存一份选中 provider 的字符串状态",
            panel.contains("var provider: String")
        )
    }

    // ------------------------------------------------------------ 文案：标签不挂解释、标点全角

    @Test
    fun `开关标签不挂解释且解释落在下面的灰色小字`() {
        val page = xmlWithoutComments("page_settings.xml")
        listOf("set_auto_mic", "set_background_call", "set_keep_screen", "set_screen_off_call").forEach { name ->
            val v = stringValue("@string/$name")
            assertFalse("$name 是控件标签，不许挂括注（fontScale 1.3 会在括号处断词）：$v",
                v.contains("（") || v.contains("("))
        }
        assertTrue("自动连麦的解释行必须存在", page.contains("@string/set_auto_mic_helper"))
        assertTrue("后台继续通话的解释行必须存在", page.contains("@string/set_background_call_helper"))
        assertTrue("通话中常亮的解释行必须存在", page.contains("@string/set_keep_screen_helper"))
        assertTrue("熄屏继续通话的解释行必须存在", page.contains("@string/set_screen_off_call_helper"))
        assertTrue("解释行必须用灰色小字样式", page.contains("style=\"@style/ZhiqiuSwitchHelper\""))
        assertTrue(
            "灰色小字必须是辅助档（BodySmall 12sp）",
            themesXml().contains("name=\"ZhiqiuSwitchHelper\" parent=\"TextAppearance.Material3.BodySmall\""),
        )
        assertTrue(
            "自动连麦的说明必须在开关之后（顺序错了会跑到上一段去）",
            page.indexOf("@string/set_auto_mic_helper") > page.indexOf("@id/swAutoMic"),
        )
        assertTrue(
            "后台继续通话的说明必须在开关之后",
            page.indexOf("@string/set_background_call_helper") > page.indexOf("@id/swBackgroundCall"),
        )
        assertTrue(
            "通话中常亮的说明必须在开关之后",
            page.indexOf("@string/set_keep_screen_helper") > page.indexOf("@id/swKeepScreen"),
        )
        assertTrue(
            "熄屏继续通话的说明必须在开关之后",
            page.indexOf("@string/set_screen_off_call_helper") > page.indexOf("@id/swScreenOffCall"),
        )
    }

    @Test
    fun `状态行统一全角冒号且控件标签不带半角标点`() {
        listOf("set_conn_ok", "set_conn_ing", "set_conn_off", "set_busy_none", "set_busy_self", "set_busy_other")
            .forEach { name ->
                val v = stringValue("@string/$name")
                assertTrue("$name 必须用全角冒号：$v", v.contains("："))
                assertFalse("$name 不许出现半角冒号：$v", v.contains(":"))
            }
        listOf("set_auto_mic", "set_background_call", "crash_title", "crash_share").forEach { name ->
            val v = stringValue("@string/$name")
            assertFalse(
                "$name 是控件标签，不许带括号或半角标点：$v",
                v.any { it in "（():,，" },
            )
        }
        assertFalse("旧文案「自动连麦（连上就开麦）」必须删干净", stringsXml().contains("自动连麦（"))
        assertFalse("旧文案「息屏继续通话」必须删干净", stringsXml().contains("息屏继续通话"))
    }
}
