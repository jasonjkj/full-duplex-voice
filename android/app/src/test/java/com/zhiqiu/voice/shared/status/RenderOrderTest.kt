package com.zhiqiu.voice.shared.status

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * JVM-06：render 派发顺序契约（D1）。
 * 断言「每个事件的共享同步面 + 顺序」是数据而不是散落分支里的隐式约定。
 */
class RenderOrderTest {

    @Test
    fun `状态事件先涟漪再状态条再打断键`() {
        assertEquals(
            listOf(RenderSurface.RIPPLE, RenderSurface.STATUS, RenderSurface.SPEAK),
            renderSurfaces(RenderKind.STATE),
        )
    }

    @Test
    fun `服务端元信息只动状态条与打断键`() {
        assertEquals(
            listOf(RenderSurface.STATUS, RenderSurface.SPEAK),
            renderSurfaces(RenderKind.META),
        )
    }

    @Test
    fun `占用方变化先换占用面板最后画涟漪`() {
        assertEquals(
            listOf(RenderSurface.BUSY, RenderSurface.STATUS, RenderSurface.SPEAK, RenderSurface.RIPPLE),
            renderSurfaces(RenderKind.AUDIO_RES),
        )
    }

    @Test
    fun `挂断先复位通话键再状态条`() {
        assertEquals(
            listOf(RenderSurface.MIC, RenderSurface.STATUS, RenderSurface.SPEAK),
            renderSurfaces(RenderKind.HANGUP),
        )
    }

    @Test
    fun `连接中与连上同序且先复位麦克风再刷新外壳`() {
        val expected = listOf(
            RenderSurface.MIC, RenderSurface.UI, RenderSurface.CONN, RenderSurface.STATUS, RenderSurface.LOGS
        )
        assertEquals(expected, renderSurfaces(RenderKind.CONNECTING))
        assertEquals(expected, renderSurfaces(RenderKind.CONNECTED))
    }

    @Test
    fun `纯载荷事件不碰共享面`() {
        listOf(
            RenderKind.LOG, RenderKind.USER, RenderKind.AI_DELTA, RenderKind.AI_DONE,
            RenderKind.INBOUND_MEDIA, RenderKind.AI_AUDIO, RenderKind.SESSION_ID,
            RenderKind.OVERRIDES, RenderKind.LEVEL, RenderKind.PLAY_LEVEL,
        ).forEach {
            assertTrue("$it 不应有共享面", renderSurfaces(it).isEmpty())
        }
    }

    @Test
    fun `每个事件的面不重复`() {
        RenderKind.values().forEach { assertTrue("$it 有重复面", renderSurfaces(it).distinct() == renderSurfaces(it)) }
    }
}
