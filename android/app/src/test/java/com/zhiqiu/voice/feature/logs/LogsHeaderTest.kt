package com.zhiqiu.voice.feature.logs

import com.zhiqiu.voice.R
import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * 日志页头部状态文案的取值顺序（B2 把「读 Prefs」改成「宿主注入快照」时钉住）。
 *
 * 现状：在线优先；不在线时，若开了自动连接则显示「离线（自动连接中）」，否则显示「离线」。
 */
class LogsHeaderTest {

    @Test
    fun `在线时显示在线文案`() {
        assertEquals(
            R.string.log_state_online,
            logsStateRes(LogsConnectionFacts(online = true, autoConnect = true, host = "ws://x")),
        )
    }

    @Test
    fun `离线且开了自动连接时显示自动连接中`() {
        assertEquals(
            R.string.log_state_offline_auto,
            logsStateRes(LogsConnectionFacts(online = false, autoConnect = true, host = "ws://x")),
        )
    }

    @Test
    fun `离线且没开自动连接时显示纯离线`() {
        assertEquals(
            R.string.log_state_offline,
            logsStateRes(LogsConnectionFacts(online = false, autoConnect = false, host = "ws://x")),
        )
    }
}
