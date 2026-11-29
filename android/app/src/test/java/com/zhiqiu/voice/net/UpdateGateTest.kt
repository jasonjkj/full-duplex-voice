package com.zhiqiu.voice.net

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 更新判定与展示格式钉现状（R8 抽取前先写）。
 *
 * 现状要点（别顺手「修」）：
 *  - 进度百分比在总长为 0/未知时按 0 处理，避免除零；done 超过 total 时不夹断（维持现状）。
 *  - 包大小文案固定一位小数 MB。
 *  - 清单缺 apkUrl 或 sha256 任一项即**拒绝安装**（校验值是唯一完整性凭据，不许绕过）。
 */
class UpdateGateTest {

    private fun info(apkUrl: String = "/dl/app.apk", sha: String = "a".repeat(64)) =
        UpdateInfo(versionCode = 100, versionName = "1.0", size = 1048576L, sha256 = sha, apkUrl = apkUrl)

    // ------------------------------------------------- 下载进度百分比

    @Test
    fun `进度百分比按长除计算`() {
        assertEquals(50, downloadPercent(50, 100))
        assertEquals(0, downloadPercent(0, 100))
        assertEquals(100, downloadPercent(100, 100))
    }

    @Test
    fun `总长为零或负数时按 0 处理，不除零`() {
        assertEquals(0, downloadPercent(10, 0))
        assertEquals(0, downloadPercent(10, -1))
    }

    @Test
    fun `已下载超过总长时夹断到 100（进度条不越界）`() {
        assertEquals(100, downloadPercent(120, 100))
        assertEquals(100, downloadPercent(200, 100))
    }

    // ------------------------------------------------- 包大小文案

    @Test
    fun `包大小文案是一位小数的 MB`() {
        assertEquals("1.0", sizeMbText(1048576L))
        assertEquals("0.0", sizeMbText(0L))
        assertEquals("1.5", sizeMbText(1572864L))
    }

    // ------------------------------------------------- 清单缺项

    @Test
    fun `清单完整时无缺项`() {
        assertTrue(missingUpdateRequirements(info()).isEmpty())
    }

    @Test
    fun `缺 apkUrl 或缺 sha256 都是拒绝项，两项都缺就都报`() {
        assertEquals(setOf(UpdateRequirement.APK_URL), missingUpdateRequirements(info(apkUrl = "  ")))
        assertEquals(setOf(UpdateRequirement.SHA256), missingUpdateRequirements(info(sha = "")))
        assertEquals(
            setOf(UpdateRequirement.APK_URL, UpdateRequirement.SHA256),
            missingUpdateRequirements(info(apkUrl = "", sha = "  ")),
        )
    }
}
