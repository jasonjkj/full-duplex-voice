package com.zhiqiu.voice.domain.overrides

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 单选唯一状态源的不变量：**任意时刻整组最多一项选中，非空组恒为 1**。
 *
 * ## 为什么要有这条测试（2026-11-06 真 bug）
 * 三槽面板里 Gateway 知秋与火山豆包**同时显示实心圆**。根因有两条，叠在一起才炸：
 *  1. `RadioButton.isChecked = true` 写在 `addView` **之前** → RadioGroup 的 `mCheckedId`
 *     恒为 -1，组并不知道谁被选中；
 *  2. 按服务端分类把选项拆成**多个** RadioGroup，跨组切换时旧组不会自动清勾选。
 * 修法是「选中态只有一份」（本类）+ 先 `addView` 再 `group.check(id)`（见 SlotPanel）。
 *
 * 本测试钉：无论初值来自服务端默认项还是本地已选值、无论怎么切，
 * [SingleChoice.selectedCount] 恒为 1。显示层（现在是真下拉框）的形态由
 * `SettingsSlotStructureTest` 的源码断言覆盖 —— JVM 单测没有 Robolectric，
 * 不能实例化真实 View，这一点在结构测试里写明。
 */
class SingleChoiceTest {

    /** 三个选项、三种分类：覆盖「本地已选 ≠ 服务端默认」「同档多项」两种形状。 */
    private fun menu(): SlotMenu = SlotMenu(
        default = "server-default",
        options = listOf("server-default", "local-pick", "third"),
        meta = mapOf(
            "server-default" to ProviderMeta(label = "服务端默认", tier = "local"),
            "local-pick" to ProviderMeta(label = "本地已选", tier = "paid"),
            "third" to ProviderMeta(label = "第三项", tier = "paid"),
        ),
    )

    private fun checkedCount(choice: SingleChoice, options: List<String>): Int =
        options.count { choice.isSelected(it) }

    @Test
    fun `服务端默认项与本地已选项不同时整组仍只有一项选中`() {
        // 三个槽用的是同一模板，各钉一条，避免只修「大脑」
        listOf("llm", "asr", "tts").forEach { slot ->
            val m = menu()
            val choice = SingleChoice(m.options, "local-pick")
            assertEquals("$slot：本地已选项必须生效", "local-pick", choice.selected)
            assertEquals("$slot：整组选中数必须恒为 1", 1, checkedCount(choice, m.options))
        }
    }

    @Test
    fun `本地没有选择时落服务端默认项且只有一个选中`() {
        val m = menu()
        val choice = SingleChoice(m.options, current = "", default = m.default)
        assertEquals("服务端默认项生效", m.default, choice.selected)
        assertEquals(1, checkedCount(choice, m.options))
    }

    @Test
    fun `默认项不在选项里时不假设第一项就是默认项`() {
        // gateway/core/wiring.py 的 _slot() 只在默认项已在 options 里时才提到第一位，
        // test_gateway.py 里就有 default="fake", options=["fake2"] 这种合法下发。
        val choice = SingleChoice(listOf("fake2"), current = "", default = "fake")
        assertEquals("默认项不可用时回落当前生效值（第一项）", "fake2", choice.selected)
        assertEquals(1, choice.selectedCount())
        assertFalse("不能把不在选项里的默认项当成选中项", choice.isSelected("fake"))
    }

    @Test
    fun `默认项在选项里但不在第一位时仍选默认项`() {
        val m = menu()
        // 服务端没把默认项排到第一位（顺序由服务端决定，客户端不猜）
        val options = listOf("third", "local-pick", m.default)
        val choice = SingleChoice(options, current = "", default = m.default)
        assertEquals("默认项只要在选项里就必须被选中", m.default, choice.selected)
        assertEquals(1, checkedCount(choice, options))
    }

    @Test
    fun `本地值已不在服务端选项里时落服务端默认项`() {
        val m = menu()
        val choice = SingleChoice(m.options, current = "provider-removed-by-server", default = m.default)
        assertEquals(m.default, choice.selected)
        assertEquals(1, checkedCount(choice, m.options))
    }

    @Test
    fun `空选项时选中数为 0 而不是崩`() {
        val choice = SingleChoice(emptyList(), "anything")
        assertEquals("", choice.selected)
        assertEquals(0, choice.selectedCount())
        assertFalse(choice.select("anything"))
    }

    @Test
    fun `反复切换后仍恒为一项选中`() {
        val m = menu()
        val choice = SingleChoice(m.options, m.default)
        m.options.forEach { opt ->
            choice.select(opt)
            assertEquals("切到 $opt 后整组选中数必须恒为 1", 1, checkedCount(choice, m.options))
        }
        assertEquals("最后停在最后一个被选的项", m.options.last(), choice.selected)
    }

    @Test
    fun `非法值与重复值不改变选中状态`() {
        val choice = SingleChoice(menu().options, "third")
        assertFalse("不存在的选项必须被忽略", choice.select("nope"))
        assertEquals("third", choice.selected)
        assertFalse("重复选中同一项不算变化", choice.select("third"))
        assertEquals(1, choice.selectedCount())
    }

    @Test
    fun `选中项数在任意时刻只可能是 0 或 1`() {
        val m = menu()
        val choice = SingleChoice(m.options, m.default)
        val seen = HashSet<Int>()
        seen += checkedCount(choice, m.options)
        m.options.forEach { opt ->
            choice.select(opt)
            seen += checkedCount(choice, m.options)
        }
        assertTrue("出现过多选状态：$seen", seen.all { it == 0 || it == 1 })
    }
}
