package com.zhiqiu.voice.res

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import javax.xml.parsers.DocumentBuilderFactory
import org.w3c.dom.Element
import org.w3c.dom.Node

/**
 * 对话页通话入口布局守卫（纯文件断言，**没有 Robolectric**）。
 *
 * 能证明的：控件挂在哪个容器、兄弟顺序、可见性条件、dp 数值、有没有弹窗调用。
 * **不能证明的**：真机上画出来好不好看、红色圆有没有压到标题、点击区手感 ——
 * 那些只能看图/上手点，单测数字不能当「形态已验证」。
 *
 * 本机无真机、无模拟器（`emulator` 不存在、`adb devices` 为空、无 AVD），
 * 也**没有 Robolectric**：所以本文件里的「一般大」只等于 **XML 盒尺寸相等**，
 * 实际渲染出来的视觉大小**未验**，不许拿本文件当形态证据。
 */
class ChatCallEntryLayoutTest {

    private val res = File("src/main/res")
    private val factory = DocumentBuilderFactory.newInstance()

    // ------------------------------------------------------------ 用例

    @Test
    fun `通话入口在标题栏菜单里，且排在新建对话左边`() {
        val items = children(load("menu/toolbar_main.xml").documentElement)
            .filter { it.tagName == "item" }
        assertEquals(
            listOf("@+id/action_call", "@+id/action_new_chat"),
            items.map { it.getAttribute("android:id") },
        )
        // 走 actionLayout（自定义 48dp 触控件），而不是 24dp 的菜单小图标
        assertEquals("@layout/view_toolbar_call", items[0].getAttribute("app:actionLayout"))
        assertEquals("always", items[0].getAttribute("app:showAsAction"))
    }

    @Test
    fun `输入行只有输入框、发送（打断仅出声时临时出现），不再有加号与电话键`() {
        val chat = load("layout/page_chat.xml")
        val bar = requireNotNull(findById(chat.documentElement, "edtInput")).parentNode as Element

        assertEquals(
            listOf("@+id/edtInput", "@+id/btnBarge", "@+id/btnSend"),
            children(bar).map { it.getAttribute("android:id") },
        )
        // 2026-11-07 拍板：上行发图链路从未实现（服务端无多模态、点开还崩），入口删掉
        assertTrue(findById(chat.documentElement, "icAttach") == null)
        // 电话键（以及它的通话语义）不许再出现在对话页布局里
        assertTrue(findById(chat.documentElement, "icMicToggle") == null)
        assertTrue(findById(chat.documentElement, "btnCall") == null)
    }

    @Test
    fun `输入行间距：文字左内缩 0dp（胶囊 16dp 兜住）、输入框与发送 8dp`() {
        val chat = load("layout/page_chat.xml")
        val input = requireNotNull(findById(chat.documentElement, "edtInput"))
        val send = requireNotNull(findById(chat.documentElement, "btnSend"))
        // 去掉加号后：胶囊 paddingStart 16 + 输入框 0 = 文字起于 16dp
        assertEquals("0dp", input.getAttribute("android:layout_marginStart"))
        assertEquals("0dp", input.getAttribute("android:paddingStart"))
        assertEquals("8dp", send.getAttribute("android:layout_marginStart"))
    }

    @Test
    fun `发送键 40dp 正圆，空输入时整颗不显示`() {
        val send = requireNotNull(findById(load("layout/page_chat.xml").documentElement, "btnSend"))
        assertEquals("@style/ZhiqiuSendFab", send.getAttribute("style"))
        // 初始 gone：空输入时不占位；有字才由 TextWatcher 显出来
        assertEquals("gone", send.getAttribute("android:visibility"))

        val fab = styleItems("ZhiqiuSendFab")
        assertEquals("40dp", fab["fabCustomSize"])
        assertEquals("20dp", fab["maxImageSize"])
        // M3 FAB 缺省是圆角方块，必须靠 shapeAppearanceOverlay 拉成正圆（真机反馈「圆角挺奇怪」）
        assertEquals("@style/ShapeAppearance.Zhiqiu.Circle", fab["shapeAppearanceOverlay"])
        val shape = styleItems("ShapeAppearance.Zhiqiu.Circle")
        assertEquals("50%", shape["cornerSize"])
        assertEquals("rounded", shape["cornerFamily"])

        val binder = File("src/main/java/com/zhiqiu/voice/feature/chat/ChatBinder.kt").readText()
        // 发送键的显隐只跟输入框文字有关，通话键不在这个监听里（不许因打字藏挂断）
        assertTrue(
            "输入监听必须只驱动 btnSend（空输入 → GONE）",
            binder.contains("val btn = views?.btnSend") &&
                binder.contains("if (s.isNullOrBlank()) View.GONE else View.VISIBLE"),
        )
    }

    @Test
    fun `引擎简称与状态文字同一行且单行省略（实际截断未验）`() {
        val chat = load("layout/page_chat.xml").documentElement
        // 2026-11-08：引擎行并进外壳状态条，不再单独占对话页一行
        assertEquals(null, findById(chat, "tvSlotStatus"))

        val shell = load("layout/activity_main.xml").documentElement
        val tv = requireNotNull(findById(shell, "tvSlotStatus")) { "外壳里找不到 tvSlotStatus" }
        val strip = requireNotNull(findById(shell, "llStatusStrip")) { "外壳里找不到 llStatusStrip" }
        assertTrue("引擎简称必须在状态条内（同一行）", isDescendant(strip, tv))
        assertEquals("1", tv.getAttribute("android:maxLines"))
        assertEquals("end", tv.getAttribute("android:ellipsize"))
        assertEquals("96dp", tv.getAttribute("android:maxWidth"))
        // 话筒图标也在同一行、且在状态文字之前
        assertTrue(findById(shell, "ivMic") != null)
        // 局限：没有 Robolectric / 真机，省略号是否真的出现、11sp 下多宽会溢出，**未验**。
    }

    @Test
    fun `通话键 48dp 触控、32dp 图形，三态视图齐备`() {
        val call = load("layout/view_toolbar_call.xml").documentElement
        assertEquals("48dp", call.getAttribute("android:layout_width"))
        assertEquals("48dp", call.getAttribute("android:layout_height"))
        assertEquals("true", call.getAttribute("android:clickable"))

        val glyph = requireNotNull(findById(call, "icCallGlyph"))
        val glyphW = glyph.getAttribute("android:layout_width")
        assertEquals("32dp", glyphW)
        assertEquals("32dp", glyph.getAttribute("android:layout_height"))

        // 「与新建一般大」：从菜单里实际挂的图标取固有尺寸，再与通话键图形比，
        // 不写死 drawable 文件名 —— 把 action_new_chat 换回 24dp 图标时这条必须红。
        // 局限：只证明 XML 盒尺寸相等；无 Robolectric、无模拟器/真机截图，**形态未验**。
        val newChat = children(load("menu/toolbar_main.xml").documentElement)
            .single { it.getAttribute("android:id") == "@+id/action_new_chat" }
        val iconRef = newChat.getAttribute("android:icon")
        assertTrue("action_new_chat 必须声明图标，实际=$iconRef", iconRef.startsWith("@drawable/"))
        val iconW = load("drawable/${iconRef.removePrefix("@drawable/")}.xml")
            .documentElement.getAttribute("android:width")
        assertEquals("32dp", iconW)
        assertEquals(iconW, glyphW)

        // 圈底两态同径 24dp，只换画法：未通话 = 1.5dp 细描边圆圈（对齐「新建对话」⊕ 的线条语言），
        // 通话中 = 红实心圆。24dp = 「新建」⊕ 的实测墨迹 23.3×24dp。
        val circle = requireNotNull(findById(call, "vCallCircle")) { "通话键找不到圈底 vCallCircle" }
        assertEquals("24dp", circle.getAttribute("android:layout_width"))
        assertEquals("24dp", circle.getAttribute("android:layout_height"))
        assertEquals("@drawable/bg_call_outline", circle.getAttribute("android:background"))
        assertEquals("圈底默认可见（未通话是描边圈）", "", circle.getAttribute("android:visibility"))
        val outline = load("drawable/bg_call_outline.xml").documentElement
        val stroke = children(outline).single { it.tagName == "stroke" }
        val strokeDp = stroke.getAttribute("android:width").removeSuffix("dp").toFloat()
        assertTrue("描边宽度应 ≈ 图标线宽（1–2dp），实际 ${strokeDp}dp", strokeDp in 1f..2f)

        // 字形墨迹：未通话 12dp（圈内留 padding）、通话中 16dp。各自 32dp 盒 + group 等比缩放。
        // 未通话 call 的墨迹是 18 单位（viewport 24）→ 32dp 盒里是 24dp；通话中 call_end 是 24 单位 → 32dp。
        // 因此 墨迹 = 32 × (18/24 或 1) × scaleX。
        val idleGlyph = load("drawable/ic_call.xml").documentElement
        val hangupGlyph = load("drawable/ic_call_hangup_32.xml").documentElement
        assertEquals("32dp", idleGlyph.getAttribute("android:width"))
        assertEquals("32dp", hangupGlyph.getAttribute("android:height"))
        val idleInk = 32f * (18f / 24f) * groupScale(idleGlyph)
        val hangupInk = 32f * groupScale(hangupGlyph)
        assertEquals("未通话听筒墨迹应为 12dp（圈内留 padding）", 12f, idleInk, 0.5f)
        assertEquals("通话中挂断墨迹应为 16dp（圈内留 4dp 边）", 16f, hangupInk, 0.5f)
        for ((name, ink) in listOf("未通话" to idleInk, "通话中" to hangupInk)) {
            assertTrue("$name 字形必须 ≥ 10dp 才看得清，实际 ${ink}dp", ink >= 10f)
            assertTrue(
                "$name 字形必须缩进圈里（圆内留 ≥2dp padding）：字形 ${ink}dp vs 圈 24dp",
                ink <= 24f - 4f,
            )
        }
        // 连接中：进行中指示
        val progress = requireNotNull(findById(call, "pbCallConnecting"))
        assertEquals("gone", progress.getAttribute("android:visibility"))
    }

    @Test
    fun `通话键按下反馈与新建对话菜单项是同一份背景`() {
        // 断言对象：layout/view_toolbar_call.xml 的 root（android:id=@+id/flCallKey）的 android:background
        val call = load("layout/view_toolbar_call.xml").documentElement
        assertEquals("@+id/flCallKey", call.getAttribute("android:id"))
        // 直接复用工具栏菜单项的背景 attr（AppCompat 的 abc_action_bar_item_background_material），
        // 按下圆径 / 波纹颜色 / 有无边框与右边「新建对话」天然一致。
        assertEquals("?attr/actionBarItemBackground", call.getAttribute("android:background"))
        // 不许再自绘固定半径的 ripple：40dp 圆比菜单项铺满 48dp 框的波纹小一圈（真机观感「两个按钮不一样大」）
        assertFalse(
            "不许再自绘固定半径的 ripple，必须复用 ?attr/actionBarItemBackground",
            File(res, "drawable/bg_toolbar_call_ripple.xml").exists(),
        )
    }

    @Test
    fun `通话入口不是弹窗、也不在标题栏塞胶囊或浮层`() {
        // 1) 布局里没有 Dialog / 浮层覆盖消息列表
        for (f in listOf("layout/page_chat.xml", "layout/view_toolbar_call.xml")) {
            val root = load(f).documentElement
            assertEquals("布局里不许出现弹窗控件：$f", 0, countTag(root, "Dialog"))
            assertEquals("布局里不许出现弹窗控件：$f", 0, countTag(root, "AlertDialog"))
            assertTrue("布局里不许出现浮层卡片：$f", countTag(root, "MaterialCardView") == 0)
        }
        // 2) 标题栏没有新增背景色块，也没有塞自定义子 View（通话键走 menu 的 actionLayout）
        val toolbar = requireNotNull(findById(load("layout/activity_main.xml").documentElement, "toolbar"))
        assertFalse("标题栏不许新增背景：${toolbar.getAttribute("android:background")}",
            toolbar.hasAttribute("android:background"))
        assertTrue("标题栏不许塞浮层/胶囊子控件", children(toolbar).isEmpty())

        // 3) 通话入口的装配代码里没有 Dialog 调用
        val binder = File("src/main/java/com/zhiqiu/voice/feature/chat/ChatBinder.kt").readText()
        assertFalse("通话入口不许做成 Dialog", binder.contains("Dialog"))
    }

    @Test
    fun `被占恢复入口的命中区只在可点态撑到 48dp，不靠 padding 撑高状态条`() {
        val busy = requireNotNull(
            findById(load("layout/activity_main.xml").documentElement, "llBusy"),
        ) { "activity_main 找不到 llBusy" }
        // 静态布局里不许用 padding 伪造命中区：padding 会把整条状态栏常态撑高
        for (attr in listOf(
            "android:padding", "android:paddingVertical",
            "android:paddingTop", "android:paddingBottom",
        )) {
            assertFalse("llBusy 不许用 $attr 撑命中区", busy.hasAttribute(attr))
        }
        // 动态命中区：被占用（held）时 minimumHeight=48dp，其余时间归零
        val main = File("src/main/java/com/zhiqiu/voice/MainActivity.kt").readText()
        assertTrue(
            "applyMicStrip 必须按 held 动态设置 48dp minimumHeight",
            main.contains("binding.llBusy.minimumHeight =") &&
                main.contains("if (held) (48 * resources.displayMetrics.density).toInt() else 0"),
        )
        // 结构断言只证明「代码这样写」；运行时真实命中区（手指点得到、
        // 无障碍焦点框大小）盖不住，只能真机验。
    }

    // ------------------------------------------------------------ 工具

    private fun load(rel: String) = factory.newDocumentBuilder().parse(File(res, rel))

    private fun children(e: Element): List<Element> {
        val out = ArrayList<Element>()
        val list = e.childNodes
        for (i in 0 until list.length) {
            val n = list.item(i)
            if (n.nodeType == Node.ELEMENT_NODE) out.add(n as Element)
        }
        return out
    }

    private fun findById(root: Element, id: String): Element? {
        if (root.getAttribute("android:id") == "@+id/$id") return root
        for (c in children(root)) findById(c, id)?.let { return it }
        return null
    }

    /** [node] 是否在 [ancestor] 子树内（同一条状态行 = 同一个 LinearLayout 下）。 */
    private fun isDescendant(ancestor: Element, node: Element): Boolean {
        if (ancestor === node) return false
        for (c in children(ancestor)) {
            if (c === node || isDescendant(c, node)) return true
        }
        return false
    }

    /** vector 里的 group 等比缩放；没有 group（1:1 渲染）时返回 1。 */
    private fun groupScale(vector: Element): Float {
        val group = children(vector).firstOrNull { it.tagName == "group" } ?: return 1f
        return group.getAttribute("android:scaleX").toFloat()
    }

    private fun countTag(root: Element, tag: String): Int {
        var n = if (root.tagName == tag) 1 else 0
        for (c in children(root)) n += countTag(c, tag)
        return n
    }

    /** 取某个 style 的 item 值（只看 values/themes.xml 这一处，够用且不引额外依赖）。 */
    private fun styleItems(name: String): Map<String, String> {
        val doc = factory.newDocumentBuilder().parse(File(res, "values/themes.xml"))
        val styles = doc.getElementsByTagName("style")
        for (i in 0 until styles.length) {
            val s = styles.item(i) as Element
            if (s.getAttribute("name") != name) continue
            return children(s).associate {
                it.getAttribute("name") to it.textContent.trim()
            }
        }
        throw AssertionError("找不到 style：$name")
    }
}
