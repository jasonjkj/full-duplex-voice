package com.zhiqiu.voice.data

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/**
 * [ConversationRepository] 契约测试（S4 接口先行，2026-11-04）。
 *
 * **对着现有实现跑**：被测对象恒为 [ConversationStore]（真实在用的那个类），
 * 断言的是行为而不是结构；不改任何实现即可跑绿。
 *
 * 标注「现状」的用例是在**钉住**当前看起来别扭的行为（含疑似 bug），
 * 换实现（Room/SQLite）时必须先决定：要么保持一致，要么显式改契约。
 */
class ConversationRepositoryContractTest {

    private fun repo(max: Int = 10): Pair<ConversationRepository, File> {
        val dir = createTempDir()
        val f = File(dir, "sessions.json")
        return ConversationStore(f, max) to f
    }

    // ---------------------------------------------------------------- load

    @Test
    fun `load 文件缺失得到空台账`() {
        val (r, _) = repo()
        r.load()

        assertEquals(0, r.list().size)
    }

    @Test
    fun `load 坏文件不抛且从空台账开始`() {
        val (r, f) = repo()
        f.parentFile!!.mkdirs()
        f.writeText("{this is not json at all")

        r.load()                       // 契约：不抛
        r.active()                     // 仍能拿到当前草稿
        assertEquals(0, r.list().size)
    }

    @Test
    fun `load 是有损重置：内存草稿与未落盘改动都会丢`() {
        val (r, _) = repo()
        r.load()
        val a = r.active()
        r.append(a.id, ROLE_USER, "第一句")
        r.get(a.id)!!.title = "手改但没落盘"
        r.create()                     // 新草稿只活在内存

        r.load()

        assertEquals("第一句", r.get(a.id)!!.title)   // 回读落盘值
        assertEquals(1, r.list().size)               // 草稿没被带进台账
    }

    // ------------------------------------------------------- list / get

    @Test
    fun `list 只含已落库会话且最近更新在前`() {
        val (r, _) = repo()
        r.load()
        val a = r.active()
        r.append(a.id, ROLE_USER, "a")
        Thread.sleep(20)
        val b = r.create()
        r.append(b.id, ROLE_USER, "b")
        Thread.sleep(20)
        val c = r.create()
        r.append(c.id, ROLE_USER, "c")

        assertEquals(listOf(c.id, b.id, a.id), r.list().map { it.id })
    }

    @Test
    fun `get 未知 id 返回 null`() {
        val (r, _) = repo()
        r.load()

        assertNull(r.get("no-such-id"))
    }

    @Test
    fun `现状：get 能取到草稿而 list 看不到`() {
        // 现状：同一仓的两个读口径分裂 —— 草稿对 get 可见、对 list 不可见。
        // 这条是「可替换实现必须照抄」的行为，不是设计目标。
        val (r, _) = repo()
        r.load()
        val d = r.create()

        assertEquals(d.id, r.get(d.id)!!.id)
        assertEquals(0, r.list().size)
    }

    // ------------------------------------------------------------- active

    @Test
    fun `active 首次隐式建草稿且幂等`() {
        val (r, _) = repo()
        r.load()

        val a = r.active()
        val b = r.active()

        assertEquals(a.id, b.id)
        assertEquals(0, r.list().size)     // 读操作不落库
    }

    // ------------------------------------------------------------- create

    @Test
    fun `create 只切当前会话不落库也不占保留名额`() {
        val (r, _) = repo(max = 2)
        r.load()
        val a = r.active()
        r.append(a.id, ROLE_USER, "a")

        repeat(3) { r.create() }           // 连点新建

        assertEquals(1, r.list().size)     // 草稿不进台账、不触发淘汰
    }

    // ------------------------------------------------------------- append

    @Test
    fun `append 空白内容静默丢弃`() {
        val (r, _) = repo()
        r.load()
        val a = r.active()

        r.append(a.id, ROLE_USER, "   ")

        assertEquals(0, r.list().size)
        assertEquals(0, r.get(a.id)!!.messages.size)
    }

    @Test
    fun `append 未知会话 id 静默丢弃不抛`() {
        // 现状：静默 no-op，调用方无法从返回值区分「写成功」与「会话没了」。
        val (r, _) = repo()
        r.load()

        r.append("no-such-id", ROLE_USER, "不应落库")

        assertEquals(0, r.list().size)
    }

    @Test
    fun `append 首条用户消息转正并定名`() {
        val (r, _) = repo()
        r.load()
        val a = r.active()
        val first = "今天过得怎么样，知秋，我跟你说个事儿"

        r.append(a.id, ROLE_USER, first)

        assertEquals(1, r.list().size)
        assertEquals(first.take(16) + "…", r.get(a.id)!!.title)

        r.append(a.id, ROLE_ASSISTANT, "好呀，你讲。")
        assertEquals(first.take(16) + "…", r.get(a.id)!!.title)   // 后续消息不改标题
    }

    @Test
    fun `append 图片消息不进历史`() {
        val (r, _) = repo()
        r.load()
        val a = r.active()
        r.append(a.id, ROLE_USER, "/tmp/a.jpg", TYPE_IMAGE)

        assertEquals(0, r.historyFor(a.id, 10).size)
    }

    // ---------------------------------------------------- replaceLastUser

    @Test
    fun `replaceLastUser 回填最后一条用户消息`() {
        val (r, _) = repo()
        r.load()
        val a = r.active()
        r.append(a.id, ROLE_USER, "占位")

        r.replaceLastUser(a.id, "识别后的文本")

        val last = r.get(a.id)!!.messages.last()
        assertEquals("识别后的文本", last.content)
        assertEquals(ROLE_USER, last.role)
    }

    @Test
    fun `replaceLastUser 最后一条不是用户消息时不动`() {
        val (r, _) = repo()
        r.load()
        val a = r.active()
        r.append(a.id, ROLE_USER, "问题")
        r.append(a.id, ROLE_ASSISTANT, "回答")

        r.replaceLastUser(a.id, "不该替换")

        assertEquals("回答", r.get(a.id)!!.messages.last().content)
    }

    @Test
    fun `replaceLastUser 未知 id 或空会话静默不动`() {
        val (r, _) = repo()
        r.load()
        val a = r.active()

        r.replaceLastUser("no-such-id", "x")
        r.replaceLastUser(a.id, "y")          // 空会话

        assertEquals(0, r.list().size)
        assertTrue(r.get(a.id)!!.messages.isEmpty())
    }

    @Test
    fun `现状：replaceLastUser 不校验空内容会覆盖成空`() {
        // 现状：append 拒收空白，replaceLastUser 却接受空白并把原消息清空 ——
        // 两条写路径对空值的口径不一致（疑似 bug，先钉住）。
        val (r, _) = repo()
        r.load()
        val a = r.active()
        r.append(a.id, ROLE_USER, "原文")

        r.replaceLastUser(a.id, "")

        assertEquals("", r.get(a.id)!!.messages.last().content)
    }

    // ---------------------------------------------------------- historyFor

    @Test
    fun `historyFor 取最近 N 条 text 且按时间序`() {
        val (r, _) = repo()
        r.load()
        val a = r.active()
        repeat(6) { r.append(a.id, if (it % 2 == 0) ROLE_USER else ROLE_ASSISTANT, "m$it") }

        val h = r.historyFor(a.id, 4)

        assertEquals(listOf("m2", "m3", "m4", "m5"), h.map { it.second })
        assertEquals(ROLE_USER, h.first().first)
    }

    @Test
    fun `historyFor 未知 id 或非正窗口返回空列表`() {
        val (r, _) = repo()
        r.load()
        val a = r.active()
        r.append(a.id, ROLE_USER, "m")

        assertTrue(r.historyFor("no-such-id", 10).isEmpty())
        assertTrue(r.historyFor(a.id, 0).isEmpty())
    }

    // --------------------------------------------------------- delete/setActive

    @Test
    fun `delete 当前会话后切到最近一条并落盘`() {
        val (r, _) = repo()
        r.load()
        val a = r.active()
        r.append(a.id, ROLE_USER, "a")
        Thread.sleep(20)
        val b = r.create()
        r.append(b.id, ROLE_USER, "b")

        r.delete(b.id)

        assertEquals(1, r.list().size)
        assertEquals(a.id, r.active().id)
    }

    @Test
    fun `delete 未知 id 静默无操作`() {
        val (r, _) = repo()
        r.load()
        val a = r.active()
        r.append(a.id, ROLE_USER, "a")

        r.delete("no-such-id")

        assertEquals(1, r.list().size)
        assertNotNull(r.get(a.id))
    }

    @Test
    fun `delete 草稿只清内存不落盘`() {
        val (r, _) = repo()
        r.load()
        val d = r.create()

        r.delete(d.id)

        assertEquals(0, r.list().size)
        assertNull(r.get(d.id))
    }

    @Test
    fun `setActive 切到已落库会话会丢弃草稿`() {
        val (r, _) = repo()
        r.load()
        val a = r.active()
        r.append(a.id, ROLE_USER, "a")
        val d = r.create()          // 未说出口的草稿

        r.setActive(a.id)

        assertEquals(a.id, r.active().id)
        assertNull(r.get(d.id))     // 离开草稿即丢弃
    }

    @Test
    fun `setActive 未知 id 静默忽略不改当前会话`() {
        // 现状：目标不存在时既不抛也不落盘，调用方只能事后回读 active() 自检。
        val (r, _) = repo()
        r.load()
        val a = r.active()
        r.append(a.id, ROLE_USER, "a")

        r.setActive("no-such-id")

        assertEquals(a.id, r.active().id)
        assertEquals(1, r.list().size)
    }

    @Test
    fun `setActive 草稿 id 只切内存`() {
        val (r, f) = repo()
        r.load()
        val a = r.active()
        r.append(a.id, ROLE_USER, "a")
        val d = r.create()

        r.setActive(d.id)

        assertEquals(d.id, r.active().id)
        assertEquals(1, r.list().size)
        assertFalse(f.readText().contains(d.id))   // 草稿 id 不落盘
    }

    // ------------------------------------------------------------- maxKeep

    @Test
    fun `maxKeep 非正数表示不淘汰`() {
        val (r, _) = repo(max = 0)
        r.load()
        repeat(4) {
            val c = r.create()
            r.append(c.id, ROLE_USER, "m$it")
        }

        assertEquals(4, r.list().size)
    }

    @Test
    fun `超过上限淘汰最旧且当前会话豁免`() {
        val (r, _) = repo(max = 3)
        r.load()
        val a = r.create()
        r.append(a.id, ROLE_USER, "a")
        Thread.sleep(20)
        val b = r.create()
        r.append(b.id, ROLE_USER, "b")
        Thread.sleep(20)
        val c = r.create()
        r.append(c.id, ROLE_USER, "c")
        Thread.sleep(20)
        val d = r.create()
        r.append(d.id, ROLE_USER, "d")      // 转正时淘汰最旧的 a（当前会话 d 豁免）

        assertNull(r.get(a.id))
        assertEquals(listOf(d.id, c.id, b.id), r.list().map { it.id })

        r.maxKeep = 2
        r.append(c.id, ROLE_USER, "c2")      // 触发淘汰：b 最旧、d 是当前会话

        assertNull(r.get(b.id))
        assertNotNull(r.get(d.id))
    }

    // ---------------------------------------------------------- 引用/持久化

    @Test
    fun `现状：get 返回内存活引用，改字段不会落盘`() {
        // 现状：仓把可变对象直接交出去，封装是漏的；换实现（Room）时这条会变。
        val (r, f) = repo()
        r.load()
        val a = r.active()
        r.append(a.id, ROLE_USER, "原文")

        r.get(a.id)!!.title = "改标题"

        val reloaded = ConversationStore(f, 10).apply { load() }
        assertEquals("原文", reloaded.get(a.id)!!.title)
    }

    @Test
    fun `落盘后重新 load 消息与当前会话都不丢`() {
        val (r, f) = repo()
        r.load()
        val a = r.active()
        r.append(a.id, ROLE_USER, "记住我叫小明")
        r.append(a.id, ROLE_ASSISTANT, "记住了，小明。")

        val reloaded = ConversationStore(f, 10).apply { load() }

        assertEquals(2, reloaded.get(a.id)!!.messages.size)
        assertEquals(ROLE_ASSISTANT, reloaded.get(a.id)!!.messages[1].role)
        assertEquals(a.id, reloaded.active().id)
    }
}
