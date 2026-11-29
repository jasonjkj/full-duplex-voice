package com.zhiqiu.voice.protocol

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * JSON 事件层单测。
 *
 * 最重要的一条纪律：**未知 type 返回 null**（服务端加事件类型时老客户端不能崩）。
 */
class EventsTest {

    @Test
    fun readyParsesNestedClientHints() {
        val raw = """
            {"type":"session.ready","protocol":1,"session_id":"s-1",
             "asr":{"state":"ready"},"llm":{"provider":"dashscope","model":"qwen-plus"},
             "tts":{"chain":["pcm","mp3"]},
             "client":{"barge_mode":"energy","barge_in_rms":0.035,"frame_ms":20}}
        """.trimIndent()
        val ev = ServerEvents.parse(raw)
        assertTrue(ev is ServerEvent.Ready)
        val r = ev as ServerEvent.Ready
        assertEquals(1, r.protocol)
        assertEquals("s-1", r.sessionId)
        assertEquals("ready", r.asrState)
        assertEquals("dashscope", r.llmProvider)
        assertEquals("qwen-plus", r.llmModel)
        assertEquals(listOf("pcm", "mp3"), r.ttsChain)
        assertEquals("energy", r.bargeMode)
        assertEquals(0.035f, r.bargeInRms!!, 0.0001f)
        assertEquals(20, r.frameMs)
    }

    @Test
    fun readyParsesBargeKeywords() {
        val raw = """
            {"type":"session.ready","protocol":1,
             "client":{"barge_mode":"keyword","barge_keywords":["打断","停下","停一下"]}}
        """.trimIndent()
        val r = ServerEvents.parse(raw) as ServerEvent.Ready
        assertEquals(listOf("打断", "停下", "停一下"), r.bargeKeywords)
    }

    @Test
    fun readyOldServerWithoutBargeKeywordsGivesEmptyList() {
        // 老服务端只下发 barge_mode：不许崩，关键词回落空列表（设置页据此显示通用句）
        val raw = """{"type":"session.ready","protocol":1,"client":{"barge_mode":"keyword"}}"""
        val r = ServerEvents.parse(raw) as ServerEvent.Ready
        assertEquals(emptyList<String>(), r.bargeKeywords)
    }

    @Test
    fun readyParsesSlotMenuAndActive() {
        val raw = """
            {"type":"session.ready","protocol":1,
             "asr":{"state":"ready","provider":"sensevoice"},
             "overrides":{
               "menu":{
                 "llm":{"default":"gateway","options":["ark","gateway"],"params":{}},
                 "asr":{"default":"sensevoice","options":["sensevoice"],"params":{}},
                 "tts":{"default":"edge","options":["edge","volc"],
                        "params":{
                          "edge":[{"key":"speaker","label":"音色","kind":"enum","options":["xiaohe"],"default":"xiaohe"}],
                          "volc":[{"key":"style","label":"风格","kind":"enum","options":["tender","deep"],"default":"tender"}]}}},
               "active":{"llm":"ark","params":{"tts":{"speaker":"xiaohe"}}}}}
        """.trimIndent()
        val r = ServerEvents.parse(raw) as ServerEvent.Ready
        assertEquals("sensevoice", r.asrProvider)
        assertTrue(r.overrideMenu.supportsSlots)
        assertEquals(listOf("ark", "gateway"), r.overrideMenu.options("llm"))
        assertEquals("edge", r.overrideMenu.default("tts"))
        // 参数按 provider 声明，客户端不认引擎名
        assertEquals(listOf("speaker"), r.overrideMenu.slot("tts").paramsFor("edge").map { it.key })
        assertEquals("tender", r.overrideMenu.slot("tts").param("volc", "style")!!.effectiveDefault)
        assertEquals("ark", r.activeOverrides.slot("llm"))
        assertEquals("xiaohe", r.activeOverrides.param("tts", "speaker"))
        assertEquals("", r.activeOverrides.slot("asr"))   // 没选 = 用默认
    }

    @Test
    fun readyOldServerMenuIsRecognizedAsOutdated() {
        // 老服务端只有 llm / barge：不崩，但三槽不齐 → 设置页判「版本过旧」，asr/tts 整槽不渲染
        val raw = """
            {"type":"session.ready","protocol":1,
             "overrides":{"menu":{"llm":["ark"],"barge":["keyword"]},"active":{"llm":"ark"}}}
        """.trimIndent()
        val r = ServerEvents.parse(raw) as ServerEvent.Ready
        assertTrue(!r.overrideMenu.supportsSlots)
        assertEquals(listOf("keyword"), r.overrideMenu.options("barge"))
        assertEquals("ark", r.activeOverrides.slot("llm"))
    }

    @Test
    fun readyOverridesJunkDoesNotCrash() {
        // 值类型不对 / 槽不是对象 / 参数不是数组 → 一律当「没有」
        val raw = """
            {"type":"session.ready","protocol":1,
             "overrides":{"menu":{"llm":{"default":1,"options":"x"},"bad":[1,2],
                                  "tts":{"default":"edge","options":["edge"],"params":{"edge":{}}}},
                          "active":{"llm":42,"x":null,"params":{"tts":"nope"}}}}
        """.trimIndent()
        val r = ServerEvents.parse(raw) as ServerEvent.Ready
        assertTrue(r.overrideMenu.options("llm").isEmpty())
        assertEquals(emptyList<String>(), r.overrideMenu.options("bad"))
        assertTrue(r.overrideMenu.slot("tts").paramsFor("edge").isEmpty())
        assertTrue(r.activeOverrides.isEmpty)
    }

    @Test
    fun helloWithoutOverridesOmitsTheField() {
        val o = org.json.JSONObject(ClientMsgs.hello())
        assertTrue(o.has("type"))
        assertTrue(!o.has("overrides"))     // 缺省行为零变化
    }

    @Test
    fun helloWithOverridesOnlySendsNonBlank() {
        val raw = ClientMsgs.hello(
            overrides = mapOf("llm" to "gateway", "asr" to "  ")
        )
        val o = org.json.JSONObject(raw)
        assertEquals("gateway", o.getJSONObject("overrides").getString("llm"))
        assertTrue(!o.getJSONObject("overrides").has("asr"))   // 空值不进
    }

    @Test
    fun helloSendsNestedSlotParams() {
        val raw = ClientMsgs.hello(
            overrides = mapOf(
                "tts" to "edge",
                "params" to mapOf("tts" to mapOf("speaker" to "xiaohe", "style" to "")),
            )
        )
        val ov = org.json.JSONObject(raw).getJSONObject("overrides")
        assertEquals("edge", ov.getString("tts"))
        val p = ov.getJSONObject("params").getJSONObject("tts")
        assertEquals("xiaohe", p.getString("speaker"))
        assertTrue(!p.has("style"))     // 空值不进
    }

    @Test
    fun readyMissingSectionsAreNull() {
        val ev = ServerEvents.parse("""{"type":"session.ready","protocol":1}""")
        val r = ev as ServerEvent.Ready
        assertNull(r.sessionId)
        assertNull(r.bargeMode)
        assertNull(r.bargeInRms)
        assertTrue(r.ttsChain.isEmpty())
    }

    @Test
    fun unknownTypeReturnsNull() {
        assertNull(ServerEvents.parse("""{"type":"future_feature","x":1}"""))
        assertNull(ServerEvents.parse("""{"no_type":1}"""))
        assertNull(ServerEvents.parse("not json at all"))
        assertNull(ServerEvents.parse(""))
    }

    @Test
    fun stateAndTranscript() {
        assertEquals("speaking", (ServerEvents.parse("""{"type":"session.state","v":"speaking"}""") as ServerEvent.State).v)
        val t = ServerEvents.parse("""{"type":"input.transcript","text":"你好","final":false}""") as ServerEvent.Transcript
        assertEquals("你好", t.text)
        assertEquals(false, t.isFinal)
        // final 缺省 = true
        assertTrue((ServerEvents.parse("""{"type":"input.transcript","text":"x"}""") as ServerEvent.Transcript).isFinal)
    }

    @Test
    fun interruptAndDone() {
        val i = ServerEvents.parse("""{"type":"response.interrupt","gen":5,"seq":2,"source":"keyword"}""") as ServerEvent.Interrupt
        assertEquals(5, i.gen)
        assertEquals(2, i.seq)
        assertEquals("keyword", i.source)

        val d = ServerEvents.parse("""{"type":"response.text.done","text":"嗯","gen":5,"seq":9}""") as ServerEvent.Done
        assertEquals("嗯", d.text)
        assertEquals(5, d.gen)
        assertEquals(9, d.seq)
    }

    @Test
    fun errorAndPong() {
        val e = ServerEvents.parse("""{"type":"error","code":"tts_fail","text":"合成失败","fatal":true}""") as ServerEvent.ServerError
        assertEquals("tts_fail", e.code)
        assertEquals("合成失败", e.text)
        assertTrue(e.fatal)
        assertEquals(false, (ServerEvents.parse("""{"type":"error"}""") as ServerEvent.ServerError).fatal)

        assertEquals(123L, (ServerEvents.parse("""{"type":"pong","ts":123}""") as ServerEvent.Pong).ts)
    }

    /** 上行控制消息的字段名必须与 spec §5.1 完全一致，错一个字服务端就当未知消息丢掉。 */
    @Test
    fun clientMsgsShape() {
        val hello = ClientMsgs.hello(listOf("pcm", "mp3"))
        assertTrue(hello.contains("\"type\":\"session.hello\""))
        assertTrue(hello.contains("\"protocol\":1"))
        assertTrue(hello.contains("\"accept_audio\""))
        assertTrue(hello.contains("\"pcm\""))

        assertTrue(ClientMsgs.bargeIn().contains("\"type\":\"input.barge_in\""))

        val done = ClientMsgs.playbackDone(4)
        assertTrue(done.contains("\"type\":\"output.playback_done\""))
        assertTrue(done.contains("\"gen\":4"))

        assertTrue(ClientMsgs.reset().contains("\"type\":\"session.reset\""))
        assertTrue(ClientMsgs.flush().contains("\"type\":\"input.flush\""))
        assertTrue(ClientMsgs.ping(9L).contains("\"ts\":9"))
    }

    /** 二期-4：先暂停后裁决的两个 S→C 帧必须能解析（否则客户端忽略 → 退化成只暂停不恢复）。 */
    @Test
    fun pauseResumeParse() {
        val p = ServerEvents.parse("""{"type":"response.audio.pause","gen":3,"seq":7}""")
            as ServerEvent.AudioPause
        assertEquals(3, p.gen)
        assertEquals(7, p.seq)

        val r = ServerEvents.parse("""{"type":"response.audio.resume","gen":3,"seq":8}""")
            as ServerEvent.AudioResume
        assertEquals(3, r.gen)
        assertEquals(8, r.seq)
    }
}
