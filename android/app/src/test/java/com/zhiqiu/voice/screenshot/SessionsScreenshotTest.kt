package com.zhiqiu.voice.screenshot

import app.cash.paparazzi.InstantAnimationsRule
import app.cash.paparazzi.Paparazzi
import com.android.ide.common.rendering.api.SessionParams.RenderingMode
import com.android.resources.NightMode
import org.junit.Rule
import org.junit.Test

/**
 * 会话列表页（v3，浅色，360dp 宽）：`sessions-v3-360dp-light`。
 *
 * 重点看 `ExtendedFloatingActionButton`：页面 XML 只有 `android:src="@drawable/ic_chat_add"`，
 * **没有 `app:icon`**，所以按当前主树代码预期是「有文字、无图标」。
 * 图标那一笔还在另一个分支上、尚未合入，这张图如实反映当前主干；
 * 等那笔合入后需要重渲复核（见 `docs/screenshots/README.md` 的「待复核」一节）。
 */
class SessionsScreenshotTest {

    @get:Rule(order = 0)
    val paparazzi = Paparazzi(
        deviceConfig = ScreenshotFixtures.baseConfig,
        theme = "Theme.ZhiqiuVoice",
        renderingMode = RenderingMode.NORMAL,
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
        paparazzi.snapshot(
            ScreenshotFixtures.inflateSessions(paparazzi.layoutInflater),
            "sessions-v3-360dp-light",
        )
    }
}
