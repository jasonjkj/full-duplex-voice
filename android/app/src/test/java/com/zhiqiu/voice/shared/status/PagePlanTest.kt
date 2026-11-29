package com.zhiqiu.voice.shared.status

import com.zhiqiu.voice.R

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 切页刷新判定钉现状（R6 抽取前先写）。
 *
 * 现状要点：只有对话页显示外壳状态条与「新建对话」；对话页/设置页才允许占麦；
 * 会话页只刷会话列表、日志页只刷日志；未知页落到「像对话页那样同步标题」但
 * 其余一律不显示/不刷新（与原 `when` 的 else 分支一致）。
 */
class PagePlanTest {

    @Test
    fun `对话页：标题走连接归约，状态条与新建可见，允许占麦，刷对话区`() {
        val p = pagePlan(Page.CHAT)
        assertEquals(0, p.titleRes)
        assertTrue(p.statusStripVisible)
        assertTrue(p.newChatVisible)
        assertTrue(p.allowsMic)
        assertFalse(p.refreshSessions)
        assertFalse(p.refreshLogs)
        assertTrue(p.syncChatChrome)
    }

    @Test
    fun `会话页：标题固定，不占麦，只刷会话列表`() {
        val p = pagePlan(Page.SESSIONS)
        assertEquals(R.string.nav_sessions, p.titleRes)
        assertFalse(p.statusStripVisible)
        assertFalse(p.newChatVisible)
        assertFalse(p.allowsMic)
        assertTrue(p.refreshSessions)
        assertFalse(p.refreshLogs)
        assertFalse(p.syncChatChrome)
    }

    @Test
    fun `日志页：标题固定，不占麦，只刷日志`() {
        val p = pagePlan(Page.LOGS)
        assertEquals(R.string.nav_logs, p.titleRes)
        assertFalse(p.statusStripVisible)
        assertFalse(p.newChatVisible)
        assertFalse(p.allowsMic)
        assertFalse(p.refreshSessions)
        assertTrue(p.refreshLogs)
        assertFalse(p.syncChatChrome)
    }

    @Test
    fun `设置页：标题固定，允许占麦，但不刷任何列表`() {
        val p = pagePlan(Page.SETTINGS)
        assertEquals(R.string.nav_settings, p.titleRes)
        assertFalse(p.statusStripVisible)
        assertFalse(p.newChatVisible)
        assertTrue(p.allowsMic)
        assertFalse(p.refreshSessions)
        assertFalse(p.refreshLogs)
        assertFalse(p.syncChatChrome)
    }

    @Test
    fun `未知页与现状 else 分支一致：标题走连接归约，其余全部关闭`() {
        val p = pagePlan(99)
        assertEquals(0, p.titleRes)
        assertFalse(p.statusStripVisible)
        assertFalse(p.newChatVisible)
        assertFalse(p.allowsMic)
        assertFalse(p.refreshSessions)
        assertFalse(p.refreshLogs)
        assertFalse(p.syncChatChrome)
    }

    @Test
    fun `四页各只有一个刷新位打开，对话区同步只在对话页`() {
        assertTrue(pagePlan(Page.SESSIONS).refreshSessions != pagePlan(Page.LOGS).refreshSessions)
        assertTrue(pagePlan(Page.LOGS).refreshLogs != pagePlan(Page.SESSIONS).refreshLogs)
        assertTrue(pagePlan(Page.CHAT).syncChatChrome)
        assertFalse(pagePlan(Page.SESSIONS).syncChatChrome)
        assertFalse(pagePlan(Page.LOGS).syncChatChrome)
        assertFalse(pagePlan(Page.SETTINGS).syncChatChrome)
    }
}
