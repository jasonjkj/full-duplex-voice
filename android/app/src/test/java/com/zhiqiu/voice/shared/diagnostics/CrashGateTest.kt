package com.zhiqiu.voice.shared.diagnostics

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * 启动门禁（2026-11-04 D 组）。
 *
 * 旧实现 `CrashLog.has() || BootTrace.readPrev().isNotEmpty()`：只要上次启动没走完
 * （常见于**启动途中被系统回收**，不是崩溃）就拦进崩溃页并 finish 主界面。
 * 本测试锁死新契约：只有真实堆栈才进崩溃页；仅脚印 → 清掉、正常启动。
 */
class CrashGateTest {

    /** 真栈：无论有没有脚印都必须进崩溃页（这是唯一可靠的现场）。 */
    @Test
    fun `有真实堆栈必进崩溃页`() {
        assertEquals(LaunchGate.CRASH_PAGE, CrashLog.launchGate(hasStack = true, stuckStep = ""))
        assertEquals(LaunchGate.CRASH_PAGE, CrashLog.launchGate(hasStack = true, stuckStep = "inflate"))
    }

    /** 回归防：只剩脚印不是崩溃，不许拦用户（但要把脚印清掉，避免下次再判）。 */
    @Test
    fun `仅脚印残留不进崩溃页`() {
        assertEquals(LaunchGate.CLEAR_FOOTPRINT, CrashLog.launchGate(hasStack = false, stuckStep = "app"))
        assertEquals(LaunchGate.CLEAR_FOOTPRINT, CrashLog.launchGate(hasStack = false, stuckStep = "inflate"))
    }

    /** 正常退出/被系统回收（本轮 onCreate 已 done）→ 什么都不做。 */
    @Test
    fun `无栈无脚印就正常启动`() {
        assertEquals(LaunchGate.NORMAL, CrashLog.launchGate(hasStack = false, stuckStep = ""))
    }
}
