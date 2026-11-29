package com.zhiqiu.voice.screenshot

import android.view.View
import app.cash.paparazzi.InstantAnimationsRule
import app.cash.paparazzi.Paparazzi
import com.android.ide.common.rendering.api.SessionParams.RenderingMode
import com.android.resources.NightMode
import org.junit.Rule
import org.junit.Test

/**
 * 设置页基线两张（v3）：360dp 宽、整页高度、**浅色 / 深色**。
 *
 * 出图命令与口径见 `docs/screenshots/README.md`；屏幕参数与假数据见 [ScreenshotFixtures]。
 *
 * 两个必须遵守的细节：
 * - 规则顺序：`InstantAnimationsRule` 在 Paparazzi **之内**（order 更大），否则会摸到宿主
 *   `android.jar` 的 `ValueAnimator` 桩 → `UnsatisfiedLinkError`；不加它则 `TextInputLayout`
 *   的 hint 不浮动，与当前值叠字（渲染假象，不是真机 bug）。
 * - `useDeviceResolution = true`：默认按逻辑像素出图会缩到 213px 宽，看不出字号。
 *
 * 快照名带 `-v3-`：不覆盖 v1/v2 旧图，便于逐版对比。
 */
class SettingsScreenshotTest {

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
    fun light() {
        paparazzi.unsafeUpdateConfig(
            deviceConfig = ScreenshotFixtures.baseConfig.copy(nightMode = NightMode.NOTNIGHT)
        )
        paparazzi.snapshot(inflate(), "settings-v3-360dp-light")
    }

    @Test
    fun dark() {
        paparazzi.unsafeUpdateConfig(
            deviceConfig = ScreenshotFixtures.baseConfig.copy(nightMode = NightMode.NIGHT)
        )
        paparazzi.snapshot(inflate(), "settings-v3-360dp-dark")
    }

    private fun inflate(): View = ScreenshotFixtures.inflateSettings(paparazzi.layoutInflater)
}
