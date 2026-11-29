package com.zhiqiu.voice

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 服务端推来的媒体落盘命名钉现状（R9 抽取前先写）。
 *
 * 现状要点（别顺手「优化」）：
 *  - 扩展名从原文件名取；原名没有扩展名时按 kind 兜底（视频 mp4 / 其它 jpg）。
 *  - 文件名只保留 `A-Za-z0-9._-`，其余一律替换成 `_`，并截到 80 字符；全空用 kind。
 */
class InboundNameTest {

    @Test
    fun `原名带扩展名就沿用`() {
        val n = inboundName("photo.png", "image")
        assertEquals("png", n.ext)
        assertEquals("photo.png", n.safeBase)
    }

    @Test
    fun `扩展名统一小写`() {
        assertEquals("png", inboundName("PHOTO.PNG", "image").ext)
    }

    @Test
    fun `没有扩展名时视频兜底 mp4、其余兜底 jpg`() {
        assertEquals("mp4", inboundName("clip", "video").ext)
        assertEquals("jpg", inboundName("memo", "image").ext)
    }

    @Test
    fun `不安全字符一律替换成下划线`() {
        assertEquals("____.png", inboundName("中文/名.png", "image").safeBase)
        assertEquals("a_b.png", inboundName("a b.png", "image").safeBase)
    }

    @Test
    fun `安全名截到 80 字符`() {
        val long = "a".repeat(100) + ".jpg"
        assertEquals(80, inboundName(long, "image").safeBase.length)
    }

    @Test
    fun `全非法字符时保留下划线，不误触发 kind 兜底`() {
        val n = inboundName("中文", "video")
        assertEquals("__".length, n.safeBase.length)
        assertTrue(n.safeBase.isNotBlank())
    }

    @Test
    fun `空名才用 kind 兜底（P3：唯一入口显式化）`() {
        assertEquals("video", inboundName("", "video").safeBase)
        assertEquals("image", inboundName("", "image").safeBase)
    }
}
