package com.zhiqiu.voice.shared.status

import com.zhiqiu.voice.R

/**
 * 切页刷新判定（纯 Kotlin，无 Android 依赖；只引用资源 id 常量，JVM 可测）。
 *
 * 为什么单独抽：`showPage` 里「哪些区域该显示 / 哪些该刷新 / 能不能占麦」原本
 * 和 View 可见性赋值混排，切页组合只能靠读代码确认（六处 refresh 各自一个 if）。
 */
object Page {
    const val CHAT = 0
    const val SESSIONS = 1
    const val LOGS = 2
    const val SETTINGS = 3
}

/**
 * 一页的刷新计划。
 *
 * @property titleRes 0 = 交给连接归约（对话页标题要带在线/离线小点）。
 * @property statusStripVisible 外壳状态条只留给对话页（设置页自有面板）。
 * @property newChatVisible 工具栏「新建对话」只在对话页显示（会话页已有文字按钮）。
 * @property allowsMic 只有对话页/设置页允许占麦，切到会话/日志就闭麦。
 * @property syncChatChrome 对话页回来时补一次状态条/播报控制/占用条。
 */
data class PagePlan(
    val titleRes: Int,
    val statusStripVisible: Boolean,
    val newChatVisible: Boolean,
    val allowsMic: Boolean,
    val refreshSessions: Boolean,
    val refreshLogs: Boolean,
    val syncChatChrome: Boolean,
)

/** 切页计划。未知页与旧 `when` 的 else 分支一致：只同步标题，其余全关。 */
fun pagePlan(page: Int): PagePlan = when (page) {
    Page.CHAT -> PagePlan(0, true, true, true, false, false, true)
    Page.SESSIONS -> PagePlan(R.string.nav_sessions, false, false, false, true, false, false)
    Page.LOGS -> PagePlan(R.string.nav_logs, false, false, false, false, true, false)
    Page.SETTINGS -> PagePlan(R.string.nav_settings, false, false, true, false, false, false)
    else -> PagePlan(0, false, false, false, false, false, false)
}
