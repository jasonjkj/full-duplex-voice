package com.zhiqiu.voice.domain.chat

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.ZoneId
import java.time.ZonedDateTime

/**
 * 时间分隔条判定与格式化（仿微信规则）。
 *
 * 所有用例固定时区与「当前时刻」，不依赖本机时钟，避免跨时区/跨天抖动。
 */
class TimeDividerTest {

    private val zone: ZoneId = ZoneId.of("Asia/Shanghai")

    private fun at(y: Int, mo: Int, d: Int, h: Int, mi: Int): Long =
        ZonedDateTime.of(y, mo, d, h, mi, 0, 0, zone).toInstant().toEpochMilli()

    // ------------------------------------------------------------ 是否显示
    @Test
    fun firstMessageAlwaysShows() {
        assertTrue(TimeDivider.shouldShowTime(null, at(2026, 11, 22, 10, 5)))
    }

    @Test
    fun gapBelowThresholdHides() {
        val prev = at(2026, 11, 22, 10, 0)
        assertFalse(TimeDivider.shouldShowTime(prev, prev + 119_000))
    }

    @Test
    fun gapAtThresholdShows() {
        val prev = at(2026, 11, 22, 10, 0)
        assertTrue(TimeDivider.shouldShowTime(prev, prev + 120_000))
    }

    @Test
    fun customGapIsInjectable() {
        val prev = at(2026, 11, 22, 10, 0)
        assertTrue(TimeDivider.shouldShowTime(prev, prev + 300_000, gapMs = 300_000))
        assertFalse(TimeDivider.shouldShowTime(prev, prev + 299_000, gapMs = 300_000))
    }

    // ------------------------------------------------------------ 格式
    @Test
    fun sameDayShowsHourMinute() {
        val now = at(2026, 11, 22, 18, 30)
        assertEquals("10:05", TimeDivider.formatTimeLabel(at(2026, 11, 22, 10, 5), now, zone))
    }

    @Test
    fun yesterdayShowsPrefix() {
        val now = at(2026, 11, 22, 9, 0)
        assertEquals("昨天 23:15", TimeDivider.formatTimeLabel(at(2026, 11, 21, 23, 15), now, zone))
    }

    @Test
    fun dayBeforeYesterdayShowsPrefix() {
        val now = at(2026, 11, 22, 9, 0)
        assertEquals("前天 09:40", TimeDivider.formatTimeLabel(at(2026, 11, 20, 9, 40), now, zone))
    }

    @Test
    fun withinWeekShowsWeekday() {
        // 2026-11-22 是周日，11-18 是周三
        val now = at(2026, 11, 22, 9, 0)
        assertEquals("星期三 21:08", TimeDivider.formatTimeLabel(at(2026, 11, 18, 21, 8), now, zone))
    }

    @Test
    fun sameYearShowsMonthDay() {
        val now = at(2026, 11, 22, 9, 0)
        assertEquals("11月8日", TimeDivider.formatTimeLabel(at(2026, 11, 8, 21, 8), now, zone))
    }

    @Test
    fun otherYearShowsFullDate() {
        // 超过一周且跨年：才走完整日期（两天内跨年仍按「前天」）；严格对齐微信只留日期
        val now = at(2026, 1, 10, 9, 0)
        assertEquals(
            "2025年12月31日",
            TimeDivider.formatTimeLabel(at(2025, 12, 31, 23, 59), now, zone)
        )
    }
}
