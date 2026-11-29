package com.zhiqiu.voice.net

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 更新包完整性校验（2026-11-04 C 组）。
 *
 * 背景：旧实现 `if (want.isNotEmpty())` 让空 sha256 直接跳过校验 —— 服务端清单
 * 漏字段或被人为删掉时，等于「任何字节都能装」，这是唯一一道完整性防线。
 */
class UpdateCheckerTest {

    /** 回归防（C12）：空/空白 sha 必须拒绝，不能当成「无需校验」。 */
    @Test
    fun `空 sha 一律拒绝`() {
        assertFalse(UpdateChecker.shaAccepted("", "abc"))
        assertFalse(UpdateChecker.shaAccepted("   ", "abc"))
        // 即便下载内容也「恰好」为空哈希，缺清单值仍然不通过
        assertFalse(UpdateChecker.shaAccepted("", ""))
    }

    @Test
    fun `sha 大小写与首尾空白不影响比对`() {
        val hex = "abc123def456"
        assertTrue(UpdateChecker.shaAccepted(hex.uppercase(), hex))
        assertTrue(UpdateChecker.shaAccepted("  $hex  ", hex))
        assertTrue(UpdateChecker.shaAccepted(hex, hex.uppercase()))
    }

    @Test
    fun `sha 不一致必须拒绝`() {
        assertFalse(UpdateChecker.shaAccepted("abc", "abd"))
        assertFalse(UpdateChecker.shaAccepted("abc", ""))
    }
}
