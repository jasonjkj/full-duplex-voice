package com.zhiqiu.voice.media

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

/**
 * 媒体落盘（I1）JVM 用例：目录自动创建、文件名规则沿用 `inboundName`、字节原样写入。
 * 对应用例集 JVM-05 扩展（真实文件 IO 在 JVM 可测，不依赖 Android）。
 */
class MediaSinkTest {

    @get:Rule
    val tmp = TemporaryFolder()

    private fun sink() = MediaSink(tmp.root.resolve("inbound-media"), clock = { 1700000000000L })

    @Test
    fun `写入成功且目录自动创建`() {
        val file = sink().save("a.png", "image", byteArrayOf(1, 2, 3))
        assertTrue(file.isFile)
        assertArrayEquals(byteArrayOf(1, 2, 3), file.readBytes())
        assertTrue(file.parentFile.isDirectory)
    }

    @Test
    fun `文件名是时间戳加安全名，已有扩展名不重复追加`() {
        val file = sink().save("photo.png", "image", byteArrayOf())
        assertEquals("1700000000000-photo.png", file.name)
    }

    @Test
    fun `原名没有扩展名时按 kind 兜底追加`() {
        val file = sink().save("clip", "video", byteArrayOf())
        assertEquals("1700000000000-clip.mp4", file.name)
    }

    @Test
    fun `不安全字符在文件名里被替换`() {
        val file = sink().save("中文.png", "image", byteArrayOf())
        assertEquals("1700000000000-__.png", file.name)
    }
}
