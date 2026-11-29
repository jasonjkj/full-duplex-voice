package com.zhiqiu.voice.screenshot

import app.cash.paparazzi.InstantAnimationsRule
import app.cash.paparazzi.Paparazzi
import com.android.ide.common.rendering.api.SessionParams.RenderingMode
import com.android.resources.NightMode
import org.junit.Rule
import org.junit.Test

/**
 * 设置页「高级设置展开」变体（v3，360dp 宽、浅色、整页高度）：
 * `settings-v3-advanced-360dp-light`。
 *
 * 三个 `TextInputLayout` 是最容易出问题的地方（hint 被截成省略号、文字与 hint 叠、
 * helper 行挤掉框高、三框间距不一致）。称呼留空看 hint 原位，地址 / token 填值看
 * hint 上浮 + helper（12sp）后的实际版面。
 *
 * 单独成类（不跟 fontScale 变体同 JVM）：layoutlib 的静态状态会跨测试类串台，
 * 出图任务已用 `forkEvery = 1` 隔离，这里也不混放不同 deviceConfig 的用例。
 */
class SettingsAdvancedScreenshotTest {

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
    fun advancedExpanded() {
        paparazzi.unsafeUpdateConfig(
            deviceConfig = ScreenshotFixtures.baseConfig.copy(nightMode = NightMode.NOTNIGHT)
        )
        paparazzi.snapshot(
            ScreenshotFixtures.inflateSettings(paparazzi.layoutInflater, advanced = true),
            "settings-v3-advanced-360dp-light",
        )
    }
}
