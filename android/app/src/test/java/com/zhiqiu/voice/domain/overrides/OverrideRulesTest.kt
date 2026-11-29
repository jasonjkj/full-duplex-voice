package com.zhiqiu.voice.domain.overrides

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

/**
 * 覆盖项的纯业务规则：候选项来源、打断方式判定、ready 回显校正。
 *
 * 铁律：候选项**只有服务端菜单一份**——客户端不再保留本地 provider 白名单
 * （从未连上 = 菜单为空 = 不渲染该槽）。
 */
class OverrideRulesTest {

    private val menu = OverrideMenu(
        slots = mapOf(
            "llm" to SlotMenu(default = "gateway", options = listOf("ark", "gateway")),
            "asr" to SlotMenu(default = "sensevoice", options = listOf("sensevoice", "火山")),
            "tts" to SlotMenu(default = "edge", options = listOf("edge", "volc")),
        ),
        barge = listOf("keyword", "energy", "off"),
    )

    // ------------------------------------------------ 候选项

    @Test
    fun `候选项只来自服务端菜单`() {
        assertEquals(listOf("ark", "gateway"), overrideCandidates(menu, "llm"))
        assertEquals(listOf("edge", "volc"), overrideCandidates(menu, "tts"))
        assertEquals(listOf("keyword", "energy", "off"), overrideCandidates(menu, "barge"))
    }

    @Test
    fun `菜单为空时没有任何候选项`() {
        assertEquals(emptyList<String>(), overrideCandidates(OverrideMenu(), "llm"))
        assertEquals(emptyList<String>(), overrideCandidates(OverrideMenu(), "asr"))
        assertEquals(emptyList<String>(), overrideCandidates(OverrideMenu(), "barge"))
    }

    @Test
    fun `老服务端缺 asr-tts 键时这两槽没有候选项`() {
        val old = OverrideMenu(
            slots = mapOf("llm" to SlotMenu(default = "ark", options = listOf("ark"))),
        )
        assertEquals(listOf("ark"), overrideCandidates(old, "llm"))
        assertEquals(emptyList<String>(), overrideCandidates(old, "asr"))
        assertEquals(emptyList<String>(), overrideCandidates(old, "tts"))
    }

    // ------------------------------------------------ 打断方式

    @Test
    fun `energy 与 off 都不是关键词打断`() {
        assertEquals(false, bargeIsKeyword("energy"))
        assertEquals(false, bargeIsKeyword("off"))
    }

    @Test
    fun `keyword 与空串都按关键词打断`() {
        assertEquals(true, bargeIsKeyword("keyword"))
        assertEquals(true, bargeIsKeyword(""))
        // 自动档 = 关键词或持续人声都能接管 → 状态条仍要提示「说打断」
        assertEquals(true, bargeIsKeyword("auto"))
    }

    // ------------------------------------------------ 回显校正

    @Test
    fun `本地没选时不校正`() {
        assertNull(correctedOverride("", active = "ark", allowed = listOf("ark", "gateway")))
    }

    @Test
    fun `服务端接受了本地值时不校正`() {
        assertNull(correctedOverride("ark", active = "ark", allowed = listOf("ark", "gateway")))
    }

    @Test
    fun `本地值不在服务端菜单里时清成用默认`() {
        assertEquals("", correctedOverride("gateway", active = "ark", allowed = listOf("ark")))
    }

    @Test
    fun `服务端没下发该键的允许集合时清掉本地选择`() {
        assertEquals("", correctedOverride("gateway", active = "ark", allowed = null))
    }

    @Test
    fun `本地值在允许集合里但服务端回显还没到时不误清`() {
        assertNull(correctedOverride("gateway", active = "ark", allowed = listOf("ark", "gateway")))
    }
}
