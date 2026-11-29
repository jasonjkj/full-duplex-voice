package com.zhiqiu.voice.res

import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import javax.xml.parsers.DocumentBuilderFactory

/**
 * 布局守卫：每个控件都必须能拿到 `layout_width` / `layout_height`。
 *
 * ## 为什么要有这条测试
 * 2026-11-01 的白屏闪退就是这么来的：设置页 27 个控件都靠 `style` 里给 layout 参数，
 * 而 **Material3 的 `Widget.Material3.*` 组件样式一律不含 layout 参数**。
 * 结果是启动时 `InflateException: You must supply a layout_width attribute.` ——
 * 界面白屏 + 直接闪退。
 *
 * **aapt 不校验、lint 不报**（layout 参数是父容器在运行时才读的），
 * 编译器完全看不出来。所以只能自己守：这条测试把整类 bug 一次性钉死。
 *
 * 判定规则（对齐 Android 真实解析顺序）：
 *  1. 控件上直接写了 layout_width/height → 通过；
 *  2. 否则看它的 `style`，**沿 parent 链往上追**，任一环定义了这两个 → 通过
 *     （本项目的 `ZhiqiuCard` / `ZhiqiuField` / `ZhiqiuFilterChip` 就是这么补的）；
 *  3. `<include>` / `<merge>` / `<fragment>` 不查（include 沿用被包含布局自己的根参数）。
 */
class LayoutParamsTest {

    private val res = File("src/main/res")
    private val layouts = File(res, "layout")

    private fun styles(): Map<String, Pair<Boolean, String?>> {
        val out = HashMap<String, Pair<Boolean, String?>>()
        val values = File(res, "values")
        if (!values.isDirectory) return out
        val factory = DocumentBuilderFactory.newInstance()
        for (f in (values.listFiles() ?: emptyArray())) {
            if (!f.name.endsWith(".xml")) continue
            val doc = factory.newDocumentBuilder().parse(f)
            val styles = doc.getElementsByTagName("style")
            for (i in 0 until styles.length) {
                val n = styles.item(i)
                val name = n.attributes.getNamedItem("name")?.nodeValue ?: continue
                val parent = n.attributes.getNamedItem("parent")?.nodeValue
                var w = false
                var h = false
                val items = (n as org.w3c.dom.Element).getElementsByTagName("item")
                for (k in 0 until items.length) {
                    val key = items.item(k).attributes.getNamedItem("name")?.nodeValue ?: ""
                    if (key.endsWith("layout_width")) w = true
                    if (key.endsWith("layout_height")) h = true
                }
                out[name] = (w && h) to parent
            }
        }
        return out
    }

    /** 沿 style parent 链追：任一环给全了就算通过。 */
    private fun styleSupplies(
        style: String, table: Map<String, Pair<Boolean, String?>>, depth: Int = 0
    ): Boolean {
        if (depth > 12) return false
        val hit = table[style] ?: return false
        if (hit.first) return true
        val p = hit.second ?: return false
        // 隐式 parent（点号记法）：Widget.Material3.Chip.Filter → Widget.Material3.Chip
        return styleSupplies(p, table, depth + 1) ||
            (p.contains('.') && styleSupplies(p.substringBeforeLast('.'), table, depth + 1))
    }

    @Test
    fun everyViewHasLayoutParams() {
        assertTrue("布局目录不存在：${layouts.absolutePath}", layouts.isDirectory)
        val table = styles()
        val factory = DocumentBuilderFactory.newInstance()
        val missing = ArrayList<String>()

        for (f in (layouts.listFiles() ?: emptyArray()).sortedByName()) {
            if (!f.name.endsWith(".xml")) continue
            val doc = factory.newDocumentBuilder().parse(f)
            val stack = ArrayList<org.w3c.dom.Node>()
            stack.add(doc.documentElement)
            while (stack.isNotEmpty()) {
                val n = stack.removeAt(stack.size - 1)
                if (n !is org.w3c.dom.Element) continue
                val tag = n.tagName
                if (tag in setOf("include", "merge", "fragment", "requestFocus", "tag")) {
                    n.children().forEach { stack.add(it) }
                    continue
                }
                val directW = n.hasAttribute("android:layout_width")
                val directH = n.hasAttribute("android:layout_height")
                if (!(directW && directH)) {
                    val style = n.getAttribute("style")
                        .takeIf { it.startsWith("@style/") }?.removePrefix("@style/")
                    val ok = style != null && styleSupplies(style, table)
                    if (!ok) {
                        missing.add("${f.name}: <$tag> id=${n.getAttribute("android:id")} style=$style")
                    }
                }
                n.children().forEach { stack.add(it) }
            }
        }

        assertTrue(
            "这些控件拿不到 layout_width/height（运行时会 InflateException 白屏闪退）：\n" +
                missing.joinToString("\n"),
            missing.isEmpty()
        )
    }

    private fun org.w3c.dom.Node.children(): List<org.w3c.dom.Node> {
        val out = ArrayList<org.w3c.dom.Node>()
        val list = childNodes
        for (i in 0 until list.length) {
            val n = list.item(i)
            if (n.nodeType == org.w3c.dom.Node.ELEMENT_NODE) out.add(n)
        }
        return out
    }

    private fun Array<File>.sortedByName() = sortedBy { it.name }
}
