package com.zhiqiu.voice.data

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Test
import java.io.File

/**
 * 会话草稿态 P0 红测试（阶段一）。
 *
 * 只测纯逻辑：临时目录 + org.json，不碰任何 Android API，可在 JVM 直接跑。
 * 每条测试头部三行注释：场景 / 断言 / 禁止的通过方式。
 * 阶段一是红测试；阶段二落地草稿态后全部转绿（回答归属已改为直接调用 answerOwner）。
 */
class ConversationDraftTest {

    private fun store(max: Int = 10): Pair<ConversationStore, File> {
        val dir = createTempDir()
        val f = File(dir, "sessions.json")
        return ConversationStore(f, max) to f
    }

    @Test
    fun `连点新建N次会持久化0条会话`() {
        // 场景：用户在对话页/会话页连点「新建」5 次，一次话都没说
        // 断言：持久会话数为 0（草稿只活在内存，不落库、不占 maxKeep、不进列表）
        // 禁止的通过方式：用 list() 过滤 messages.isEmpty() 冒充；先落库再删；靠定时清理
        val (s, _) = store()
        s.load()

        repeat(5) { s.create() }

        assertEquals("连续新建 5 次不得持久化任何会话", 0, s.list().size)
    }

    @Test
    fun `首条用户消息才落库`() {
        // 场景：新建草稿后发出首条用户消息
        // 断言：首条消息前持久会话 0 条，发出后 1 条
        // 禁止的通过方式：建会话即落库；先落库再删；靠 list() 过滤空消息冒充
        val (s, _) = store()
        s.load()
        val c = s.create()

        assertEquals("首条消息发出前不得落库", 0, s.list().size)

        s.append(c.id, ROLE_USER, "今天过得怎么样，知秋")

        assertEquals("首条用户消息后应落库 1 条", 1, s.list().size)
    }

    @Test
    fun `标题取自首条消息并带省略号`() {
        // 场景：首条用户消息较长（超过 16 字），之后还有追问
        // 断言：标题 = 首条消息前 16 字 + 「…」；后续消息不得改写标题
        // 禁止的通过方式：裸截断不加省略号；用第二条消息补标题
        val (s, _) = store()
        s.load()
        val c = s.create()

        val first = "今天过得怎么样，知秋，我跟你说个事儿"
        s.append(c.id, ROLE_USER, first)

        val expectedTitle = first.take(16) + "…"
        assertEquals("标题应取自首条用户消息并带省略号", expectedTitle, s.get(c.id)!!.title)

        s.append(c.id, ROLE_ASSISTANT, "好呀，你讲。")
        s.append(c.id, ROLE_USER, "第二条不该改标题")
        assertEquals("后续消息不得改写标题", expectedTitle, s.get(c.id)!!.title)
    }

    @Test
    fun `删除最后一个会话后不会自动生成空会话`() {
        // 场景：只剩一条会话，用户把它删掉，然后界面照常取「当前会话」
        // 断言：删除后列表为 0；再调 active() 也只能拿到内存草稿，列表仍为 0
        // 禁止的通过方式：delete() 里顺手 create()；active() 在删除路径写盘
        val (s, _) = store()
        s.load()
        val a = s.active()
        s.append(a.id, ROLE_USER, "你好")
        assertEquals(1, s.list().size)

        s.delete(a.id)
        assertEquals("删净后列表应为 0", 0, s.list().size)

        s.active()
        assertEquals("取当前会话不得把空会话写进列表", 0, s.list().size)
    }

    @Test
    fun `回答归属由发起会话id决定`() {
        // 场景：一轮回答生成期间用户切到了另一条会话
        // 断言：回答写回「发起该轮」的会话 id，不得回读 store.active()
        // 禁止的通过方式：在 AiDone 里重新取 active；用「切会话即丢弃在途回答」绕过
        val (s, _) = store()
        s.load()

        assertEquals("origin-id", s.answerOwner("origin-id", "active-id"))
    }

    @Test
    fun `草稿在切页与重启后都不是持久会话`() {
        // 场景：新建草稿后切到会话页（反复读列表）、再杀掉进程重启
        // 断言：列表始终 0 条；重新 load 后草稿不存在，草稿 id 也不在落盘文件里
        // 禁止的通过方式：把草稿塞进 items 再用 list() 隐藏；定时清理任务
        val (s, f) = store()
        s.load()
        val draft = s.create()

        assertEquals("切页读列表时草稿不得出现", 0, s.list().size)
        s.active()
        assertEquals("反复取当前会话仍不得落库", 0, s.list().size)

        val reloaded = ConversationStore(f, 10).apply { load() }
        assertEquals("重启后草稿不得成为持久会话", 0, reloaded.list().size)
        assertFalse("草稿 id 不得写进落盘文件", f.exists() && f.readText().contains(draft.id))
    }
}
