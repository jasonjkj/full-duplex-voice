package com.zhiqiu.voice.screenshot

import app.cash.paparazzi.InstantAnimationsRule
import app.cash.paparazzi.Paparazzi
import com.android.ide.common.rendering.api.SessionParams.RenderingMode
import com.android.resources.NightMode
import org.junit.Rule
import org.junit.Test

/**
 * 设置页系统大字号变体（v3，360dp 宽、浅色、高级收起，整页高度）：
 * `settings-v3-360dp-light-font13`，`fontScale = 1.3`。
 *
 * 看三件事：卡片标题（20sp）在放大后是否换行/被截断；开关行文字是否挤到轨道上；
 * 灰色 desc（12sp）折行后是否把卡片撑爆。
 *
 * 单独成类：`fontScale` 属于 deviceConfig 里最容易串台的一项，
 * 不跟浅/深色或高级展开用例共用同一个 JVM（出图任务 `forkEvery = 1`）。
 */
class SettingsFontScaleScreenshotTest {

    @get:Rule(order = 0)
    val paparazzi = Paparazzi(
        deviceConfig = ScreenshotFixtures.baseConfig,
        theme = "Theme.ZhiqiuVoice",
        renderingMode = RenderingMode.V_SCROLL,
        showSystemUi = false,
        useDeviceResolution = true,
    )

    @get:Rule(order = 1)
    val instantAnimations = InstantAnimationsRule()

    @Test
    fun font13() {
        paparazzi.unsafeUpdateConfig(
            deviceConfig = ScreenshotFixtures.baseConfig.copy(
                nightMode = NightMode.NOTNIGHT,
                fontScale = 1.3f,
            )
        )
        paparazzi.snapshot(
            ScreenshotFixtures.inflateSettings(paparazzi.layoutInflater),
            "settings-v3-360dp-light-font13",
        )
    }

    /**
     * 同一档字号 + 高级展开：`息屏继续通话` 这类开关在高级区里，
     * 收起态看不到，所以单独出一张，用来回答「1.3 倍下开关标签是否还折行」。
     */
    @Test
    fun font13AdvancedExpanded() {
        paparazzi.unsafeUpdateConfig(
            deviceConfig = ScreenshotFixtures.baseConfig.copy(
                nightMode = NightMode.NOTNIGHT,
                fontScale = 1.3f,
            )
        )
        paparazzi.snapshot(
            ScreenshotFixtures.inflateSettings(paparazzi.layoutInflater, advanced = true),
            "settings-v3-360dp-light-font13-advanced",
        )
    }
}
