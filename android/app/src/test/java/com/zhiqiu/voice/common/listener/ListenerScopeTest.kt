package com.zhiqiu.voice.common.listener

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * V2 Binder 解绑语义（主人五条硬条件）的 JVM 钉桩。
 * 用假回调/假解绑动作，不碰 framework。
 */
class ListenerScopeTest {

    @Test
    fun `解绑前回调原样执行`() {
        val scope = ListenerScope()
        var calls = 0
        val guarded = scope.guard { calls++ }
        assertTrue(scope.alive)
        guarded()
        guarded()
        assertEquals(2, calls)
    }

    @Test
    fun `单参与双参 guard 解绑前也原样透传参数`() {
        val scope = ListenerScope()
        var one: String? = null
        var two: Pair<Boolean, Int>? = null
        val g1 = scope.guard<String> { one = it }
        val g2 = scope.guard<Boolean, Int> { a, b -> two = a to b }
        g1("x")
        g2(true, 7)
        assertEquals("x", one)
        assertEquals(true to 7, two)
    }

    @Test
    fun `解绑后回调为 no-op`() {
        val scope = ListenerScope()
        var calls = 0
        val guarded = scope.guard { calls++ }
        scope.detach()
        guarded()
        guarded()
        assertEquals(0, calls)
        assertFalse(scope.alive)
    }

    @Test
    fun `重复解绑不抛且解绑动作只执行一次`() {
        val scope = ListenerScope()
        var detaches = 0
        scope.onDetach { detaches++ }
        scope.detach()
        scope.detach()
        scope.detach()
        assertEquals(1, detaches)
    }

    @Test
    fun `解绑动作按登记逆序执行`() {
        val scope = ListenerScope()
        val order = mutableListOf<Int>()
        scope.onDetach { order.add(1) }
        scope.onDetach { order.add(2) }
        scope.onDetach { order.add(3) }
        scope.detach()
        assertEquals(listOf(3, 2, 1), order)
    }

    @Test
    fun `解绑后再登记的解绑动作立即执行`() {
        val scope = ListenerScope()
        var ran = false
        scope.detach()
        scope.onDetach { ran = true }
        assertTrue(ran)
    }

    @Test
    fun `单个解绑动作抛错不拖累其它动作且作用域照样关闭`() {
        val scope = ListenerScope()
        var bad = false
        var good = false
        // 逆序执行：good 先跑，bad 抛错，最外层仍必须走完
        scope.onDetach {
            bad = true
            throw IllegalStateException("模拟解绑失败")
        }
        scope.onDetach { good = true }
        scope.detach()
        assertTrue("抛错之前的解绑动作必须照常执行", good)
        assertTrue("抛错的那个动作也确实执行过", bad)
        assertFalse(scope.alive)
        // 之后回调仍是 no-op，且重试不会重复执行
        var rerun = false
        scope.onDetach { rerun = true }
        assertTrue("已解绑后登记的动作立即执行（旧语义不变）", rerun)
    }
}
