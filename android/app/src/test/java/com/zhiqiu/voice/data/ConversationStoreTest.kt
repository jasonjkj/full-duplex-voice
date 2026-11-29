package com.zhiqiu.voice.data

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/**
 * 会话台账单测：上限淘汰 / 落盘回读 / 坏文件不崩 / 历史窗口。
 *
 * 这里只测**纯逻辑**（文件目录用临时目录），不碰任何 Android API。
 */
class ConversationStoreTest {

    private fun store(max: Int = 10): Pair<ConversationStore, File> {
        val dir = createTempDir()
        val f = File(dir, "sessions.json")
        return ConversationStore(f, max) to f
    }

    @Test
    fun `默认有一个当前草稿但不落库`() {
        val (s, _) = store()
        s.load()
        val a = s.active()
        assertEquals(0, s.list().size)      // 草稿态：没说话就不进列表
        assertEquals(a.id, s.active().id)   // 幂等：第二次拿还是它
    }

    @Test
    fun `追加消息会自动生成标题并置顶`() {
        val (s, _) = store()
        s.load()
        val a = s.active()
        s.append(a.id, ROLE_USER, "今天过得怎么样，知秋")
        assertEquals(1, s.list().size)      // 首条消息后草稿才转正
        assertEquals("今天过得怎么样，知秋", s.get(a.id)!!.title)
        s.append(a.id, ROLE_ASSISTANT, "还行，刚泡了杯茶。")
        Thread.sleep(5)
        val b = s.create()
        s.append(b.id, ROLE_USER, "另一段")
        assertEquals(b.id, s.list().first().id)   // 最新更新的在前
        assertEquals(a.id, s.list().last().id)
    }

    @Test
    fun `超过上限淘汰最旧且不动当前会话`() {
        val (s, _) = store(max = 3)
        s.load()
        val a = s.active()
        s.append(a.id, ROLE_USER, "a")
        a.updatedAt = 1
        val b = s.create()
        s.append(b.id, ROLE_USER, "b")
        b.updatedAt = 2
        val c = s.create()
        s.append(c.id, ROLE_USER, "c")
        c.updatedAt = 3
        val d = s.create()
        s.append(d.id, ROLE_USER, "d")
        d.updatedAt = 0                      // 最旧，但它是当前会话
        assertEquals(3, s.list().size)       // 第 4 条转正时已淘汰 a

        s.maxKeep = 2
        s.setActive(d.id)
        s.append(c.id, ROLE_USER, "c2")      // 触发淘汰：d 虽最旧也必须豁免
        assertEquals(2, s.list().size)
        assertTrue(s.get(d.id) != null)      // 当前会话豁免
        assertTrue(s.get(c.id) != null)      // 刚说话的那条也在
        assertTrue(s.get(b.id) == null)      // 最旧的被淘汰
    }

    @Test
    fun `落盘后重新 load 数据不丢`() {
        val (s, f) = store()
        s.load()
        val a = s.active()
        s.append(a.id, ROLE_USER, "记住我叫小明")
        s.append(a.id, ROLE_ASSISTANT, "记住了，小明。")

        val reloaded = ConversationStore(f, 10).apply { load() }
        val got = reloaded.get(a.id)
        assertEquals(2, got!!.messages.size)
        assertEquals("记住我叫小明", got.messages[0].content)
        assertEquals(ROLE_ASSISTANT, got.messages[1].role)
        assertEquals(a.id, reloaded.active().id)
    }

    @Test
    fun `坏文件不崩：从空台账开始`() {
        val (_, f) = store()
        f.parentFile!!.mkdirs()
        f.writeText("{this is not json at all")
        val s = ConversationStore(f, 10)
        s.load()                            // 不抛
        s.active()                          // 任何时刻都拿得到「当前草稿」
        assertEquals(0, s.list().size)      // 坏文件 = 空台账 + 草稿
    }

    @Test
    fun `解析跳过畸形条目但保留合法部分`() {
        val o = JSONObject()
            .put("id", "abc12345")
            .put("title", "ok")
            .put("messages", org.json.JSONArray().apply {
                put(JSONObject().put("role", "system").put("content", "你是猫"))
                put(JSONObject().put("role", ROLE_USER).put("content", "有效"))
                put(JSONObject().put("role", ROLE_ASSISTANT).put("content", "  "))
                put("not-an-object")
            })
        val c = parseConversation(o)
        assertEquals(1, c!!.messages.size)
        assertEquals("有效", c.messages[0].content)
        assertNull(parseConversation(JSONObject().put("title", "没有 id")))
    }

    @Test
    fun `历史窗口只取最近 N 条`() {
        val (s, _) = store()
        s.load()
        val a = s.active()
        repeat(6) { s.append(a.id, if (it % 2 == 0) ROLE_USER else ROLE_ASSISTANT, "m$it") }
        val h = s.historyFor(a.id, 4)
        assertEquals(listOf("m2", "m3", "m4", "m5"), h.map { it.second })
        assertEquals(ROLE_USER, h.first().first)
    }

    @Test
    fun `新建会话 id 各不相同且符合服务端白名单`() {
        val a = ConversationStore.newId()
        val b = ConversationStore.newId()
        assertNotEquals(a, b)
        assertTrue(a.matches(Regex("^[a-z0-9]{8}$")))
    }

    @Test
    fun `采纳服务端会话键后落盘且不改本地 id`() {
        val (s, f) = store()
        s.load()
        val a = s.active()
        s.append(a.id, ROLE_USER, "先聊一句")   // 草稿转正
        s.setServerId(a.id, "android:9f3c2a1b")

        assertEquals("android:9f3c2a1b", s.get(a.id)!!.serverId)
        assertEquals(a.id, s.get(a.id)!!.id)    // 台账主键仍是本地 id

        val reloaded = ConversationStore(f, 10).apply { load() }
        assertEquals("android:9f3c2a1b", reloaded.get(a.id)!!.serverId)
    }

    @Test
    fun `采纳服务端键只写目标会话`() {
        val (s, _) = store()
        s.load()
        val a = s.active()
        s.append(a.id, ROLE_USER, "A 的第一句")
        val b = s.create()
        s.append(b.id, ROLE_USER, "B 的第一句")

        s.setServerId(a.id, "android:aaa")     // reset 回来只写给发起本次连接的那条
        assertEquals("android:aaa", s.get(a.id)!!.serverId)
        assertNull(s.get(b.id)!!.serverId)     // 其它会话不受影响
    }

    @Test
    fun `未知会话采纳服务端键是静默空操作`() {
        val (s, _) = store()
        s.load()
        s.setServerId("not-exist", "android:abc")   // 不抛
        assertEquals(0, s.list().size)
    }

    @Test
    fun `删除会话后可继续聊`() {
        val (s, _) = store()
        s.load()
        val a = s.active()
        s.append(a.id, ROLE_USER, "先聊一句")   // 草稿转正
        assertEquals(1, s.list().size)

        s.delete(a.id)
        assertEquals(0, s.list().size)         // 删净不自动补空会话
        val d = s.active()                     // 再拿当前会话 = 新草稿
        assertEquals(0, s.list().size)
        s.append(d.id, ROLE_USER, "继续聊")     // 草稿再转正
        assertEquals(1, s.list().size)
        assertEquals(1, s.get(d.id)!!.messages.size)
    }
}
