package com.zhiqiu.voice.screenshot

import app.cash.paparazzi.InstantAnimationsRule
import app.cash.paparazzi.Paparazzi
import com.android.ide.common.rendering.api.SessionParams.RenderingMode
import com.android.resources.NightMode
import org.junit.After
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import java.time.ZoneId
import java.time.ZonedDateTime
import java.util.TimeZone

/**
 * 对话页两张（v3，浅色，360dp 宽）：**一屏**（`RenderingMode.NORMAL`，不做整页展开）。
 *
 * - `chat-v3-360dp-light`：输入框为空 → 生产逻辑下发送键整颗收起；
 * - `chat-v3-360dp-light-filled`：输入框已有一句中文 → 发送键出现（用来区分
 *   「有文字才出现」与「根本没渲染出来」）。
 *
 * 重点看：标题栏「● 待机」与那两个 32dp 图标（通话键 actionLayout / 新建 ⊕）、
 * 底部输入栏（+ / hint / 发送钮）与气泡的对齐和间距。
 *
 * 用例只有浅色一种 deviceConfig，不涉及 fontScale 串台。
 */
class ChatScreenshotTest {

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

    /** 时间分隔文案含「HH:mm」，锁死时区才能让 golden 可复现。 */
    private var originalTimeZone: TimeZone = TimeZone.getDefault()

    @Before
    fun fixTimeZone() {
        originalTimeZone = TimeZone.getDefault()
        TimeZone.setDefault(TimeZone.getTimeZone("Asia/Shanghai"))
    }

    @After
    fun restoreTimeZone() {
        TimeZone.setDefault(originalTimeZone)
    }

    @Test
    fun lightEmptyInput() {
        paparazzi.unsafeUpdateConfig(
            deviceConfig = ScreenshotFixtures.baseConfig.copy(nightMode = NightMode.NOTNIGHT)
        )
        paparazzi.snapshot(
            ScreenshotFixtures.inflateChat(paparazzi.layoutInflater, filled = false),
            "chat-v3-360dp-light",
        )
    }

    @Test
    fun lightFilledInput() {
        paparazzi.unsafeUpdateConfig(
            deviceConfig = ScreenshotFixtures.baseConfig.copy(nightMode = NightMode.NOTNIGHT)
        )
        paparazzi.snapshot(
            ScreenshotFixtures.inflateChat(paparazzi.layoutInflater, filled = true),
            "chat-v3-360dp-light-filled",
        )
    }

    /** 时间分隔条：首条与隔 7 分钟的那条显示，相邻 20 秒的不显示。 */
    @Test
    fun lightTimeDivider() {
        paparazzi.unsafeUpdateConfig(
            deviceConfig = ScreenshotFixtures.baseConfig.copy(nightMode = NightMode.NOTNIGHT)
        )
        val now = ZonedDateTime.of(2026, 11, 22, 10, 30, 0, 0, ZoneId.of("Asia/Shanghai"))
            .toInstant().toEpochMilli()
        paparazzi.snapshot(
            ScreenshotFixtures.inflateChat(
                paparazzi.layoutInflater,
                filled = false,
                messages = ScreenshotFixtures.timeDividerMessages(now),
                now = { now },
            ),
            "chat-v3-360dp-light-time-divider",
        )
    }

    /** 通话中：红圈 + 白色挂断；与未通话那张并排比，圈径与字形墨迹必须一样大。 */
    @Test
    fun lightInCall() {
        paparazzi.unsafeUpdateConfig(
            deviceConfig = ScreenshotFixtures.baseConfig.copy(nightMode = NightMode.NOTNIGHT)
        )
        paparazzi.snapshot(
            ScreenshotFixtures.inflateChat(paparazzi.layoutInflater, filled = false, inCall = true),
            "chat-v3-360dp-light-call",
        )
    }
}
