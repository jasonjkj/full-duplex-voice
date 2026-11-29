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
 * 会话页 FAB 结构守卫（纯 XML 断言，无 Robolectric）。
 *
 * 挡的是一类**没有任何报错**的回退：`ExtendedFloatingActionButton` 继承 `MaterialButton`，
 * 图标只认 `app:icon`，写成 `android:src` 时既不崩溃也不打日志，真机上就是「只有文字、没有图标」。
 * aapt / lint 都不会报，所以只能在单测里钉住。
 *
 * 能证明的：属性名对、图标尺寸/间距/着色声明对、图标引用存在。
 * **不能证明的**：真机画出来图标实际多大（无 Robolectric、无截图）——形态仍未验。
 */
class SessionsLayoutTest {

    private val res = File("src/main/res")

    @Test
    fun `新建会话 FAB 必须用 app icon，不许出现 android src（否则图标静默消失）`() {
        val doc = DocumentBuilderFactory.newInstance().newDocumentBuilder()
            .parse(File(res, "layout/page_sessions.xml"))
        // 断言对象：layout/page_sessions.xml 的 ExtendedFloatingActionButton（android:id=@+id/fabNewSession）
        val fab = requireNotNull(findById(doc.documentElement, "fabNewSession")) {
            "page_sessions.xml 找不到 @+id/fabNewSession"
        }

        assertFalse(
            "fabNewSession 不许写 android:src：MaterialButton 只认 app:icon，src 会被静默忽略（图标不出、无报错）",
            fab.hasAttribute("android:src"),
        )
        val icon = fab.getAttribute("app:icon")
        assertTrue("fabNewSession 必须声明 app:icon，实际='$icon'", icon.startsWith("@drawable/"))
        assertTrue(
            "app:icon 指向的 drawable 必须存在：$icon",
            File(res, "drawable/${icon.removePrefix("@drawable/")}.xml").isFile,
        )

        // 图标 20dp、间距 8dp：只占内容宽度，不参与 minHeight（M3 扩展 FAB 56dp）
        assertEquals("20dp", fab.getAttribute("app:iconSize"))
        assertEquals("8dp", fab.getAttribute("app:iconPadding"))
        // 着色必须仍是 onPrimaryContainer（白图标在浅紫容器上只有 1.29:1，会隐形）
        assertEquals("?attr/colorOnPrimaryContainer", fab.getAttribute("app:iconTint"))
        // 尺寸仍由内容决定，不许写死宽高把图标裁掉/撑大
        assertEquals("wrap_content", fab.getAttribute("android:layout_width"))
        assertEquals("wrap_content", fab.getAttribute("android:layout_height"))
    }

    // ------------------------------------------------------------ 工具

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
}
