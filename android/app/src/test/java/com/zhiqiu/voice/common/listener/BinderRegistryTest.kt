package com.zhiqiu.voice.common.listener

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * Binder 登记表契约：**构造即入册**（工厂注册）、**一次摘完**、幂等、按装配顺序、
 * 单个解绑抛错不拖累其它且册照样清空。
 */
class BinderRegistryTest {

    private class Fake(val name: String, private val log: MutableList<String>) : PageBinder {
        override fun detach() {
            log.add(name)
        }
    }

    private class Boom(private val log: MutableList<String>) : PageBinder {
        override fun detach() {
            log.add("boom")
            throw IllegalStateException("模拟 detach 抛错")
        }
    }

    @Test
    fun `bind 构造并入册并返回同类型实例`() {
        val log = mutableListOf<String>()
        val registry = BinderRegistry()
        val chat = registry.bind { Fake("chat", log) }
        assertEquals("chat", chat.name)
        assertEquals(1, registry.size)
    }

    @Test
    fun `detachAll 按装配顺序逐个解绑且册清零`() {
        val log = mutableListOf<String>()
        val registry = BinderRegistry()
        registry.bind { Fake("chat", log) }
        registry.bind { Fake("sessions", log) }
        registry.bind { Fake("logs", log) }
        registry.bind { Fake("settings", log) }
        assertEquals(4, registry.size)
        registry.detachAll()
        assertEquals(listOf("chat", "sessions", "logs", "settings"), log)
        assertEquals(0, registry.size)
    }

    @Test
    fun `重复 detachAll 不再触发第二次解绑`() {
        val log = mutableListOf<String>()
        val registry = BinderRegistry()
        registry.bind { Fake("once", log) }
        registry.detachAll()
        registry.detachAll()
        assertEquals(listOf("once"), log)
        assertEquals(0, registry.size)
    }

    @Test
    fun `空册解绑是空操作且册仍为空`() {
        val registry = BinderRegistry()
        assertEquals(0, registry.size)
        registry.detachAll()
        assertEquals(0, registry.size)
    }

    @Test
    fun `单个 Binder 抛错不拖累其它且册照样清空`() {
        val log = mutableListOf<String>()
        val registry = BinderRegistry()
        registry.bind { Fake("chat", log) }
        registry.bind { Boom(log) }
        registry.bind { Fake("logs", log) }
        registry.detachAll()
        // 抛错的 Binder 之后的解绑动作必须照常执行
        assertEquals(listOf("chat", "boom", "logs"), log)
        assertEquals(0, registry.size)
        // 册已清空：再来一次不会重复解绑
        registry.detachAll()
        assertEquals(listOf("chat", "boom", "logs"), log)
    }
}
