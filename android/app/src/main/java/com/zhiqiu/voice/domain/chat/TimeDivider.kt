package com.zhiqiu.voice.domain.chat

import java.time.DayOfWeek
import java.time.Instant
import java.time.ZoneId
import java.time.temporal.ChronoUnit
import java.util.Locale

/**
 * 聊天时间分隔条判定（仿微信，纯 Kotlin / 无 Android 依赖，JVM 可测）。
 *
 * 规则（微信官方口径，2026-11-22 落地）：
 *  - **按相邻消息间隔判定**，不是每条都插：间隔达到 [TIME_DIVIDER_GAP_MS] 才显示一条时间。
 *  - 会话第一条总是显示。
 *  - 格式随距今变化：当天 `HH:mm`；昨天 `昨天 HH:mm`；前天 `前天 HH:mm`；
 *    一周内 `星期X HH:mm`；同年 `M月d日`；跨年 `yyyy年M月d日`（严格对齐微信，超过一周只留日期）。
 *
 * 微信用 5 分钟（打字节奏）；语音对话间隔短，这里取 2 分钟，一次通话约出现 2~3 条。
 */
const val TIME_DIVIDER_GAP_MS = 120_000L

object TimeDivider {

    /** 是否在 [ts] 这条消息上方显示时间。[prevTs] = 上一条真实消息的时间；null = 会话首条。 */
    fun shouldShowTime(
        prevTs: Long?,
        ts: Long,
        gapMs: Long = TIME_DIVIDER_GAP_MS
    ): Boolean = prevTs == null || ts - prevTs >= gapMs

    /** 时间标签文案。[now] 与 [zone] 显式传入，便于测试固定时钟与时区。 */
    fun formatTimeLabel(
        ts: Long,
        now: Long,
        zone: ZoneId = ZoneId.systemDefault()
    ): String {
        val t = Instant.ofEpochMilli(ts).atZone(zone)
        val n = Instant.ofEpochMilli(now).atZone(zone)
        val hm = String.format(Locale.ROOT, "%02d:%02d", t.hour, t.minute)
        val days = ChronoUnit.DAYS.between(t.toLocalDate(), n.toLocalDate())
        return when {
            days <= 0L -> hm                                  // 当天（含时钟轻微超前）
            days == 1L -> "昨天 $hm"
            days == 2L -> "前天 $hm"
            days < 7L -> "${weekday(t.dayOfWeek)} $hm"
            t.year == n.year -> "${t.monthValue}月${t.dayOfMonth}日"
            else -> "${t.year}年${t.monthValue}月${t.dayOfMonth}日"
        }
    }

    private fun weekday(d: DayOfWeek): String = when (d) {
        DayOfWeek.MONDAY -> "星期一"
        DayOfWeek.TUESDAY -> "星期二"
        DayOfWeek.WEDNESDAY -> "星期三"
        DayOfWeek.THURSDAY -> "星期四"
        DayOfWeek.FRIDAY -> "星期五"
        DayOfWeek.SATURDAY -> "星期六"
        DayOfWeek.SUNDAY -> "星期日"
    }
}
