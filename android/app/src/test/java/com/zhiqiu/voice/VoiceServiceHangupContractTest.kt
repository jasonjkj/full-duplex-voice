package com.zhiqiu.voice

import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/**
 * 「引擎自挂断 → 快照还原 → 自动重开麦」的回归钉子（JVM 静态校验，2026-11-05 审计）。
 *
 * 行为裁决由 `micIntentAfterHangup` 的单测钉住；这里钉的是**两条挂断路径都接上了它**——
 * 出 bug 的那一侧（引擎自挂断）正是漏接，所以必须在源码层面也钉一道。
 * 纯 JVM 可跑，不需要 Robolectric / 真机。
 */
class VoiceServiceHangupContractTest {

    private val source: File = findSource("VoiceService.kt")

    private fun findSource(name: String): File {
        val start = File(System.getProperty("user.dir") ?: ".").absoluteFile
        val tried = mutableListOf<String>()
        for (anchor in generateSequence(start) { it.parentFile }) {
            for (rel in listOf(
                "app/src/main/java/com/zhiqiu/voice/$name",
                "android/app/src/main/java/com/zhiqiu/voice/$name",
            )) {
                val candidate = File(anchor, rel)
                tried.add(candidate.path)
                if (candidate.isFile) return candidate
            }
        }
        error(
            "找不到 $name（user.dir=${System.getProperty("user.dir")}）；已尝试：\n" +
                tried.joinToString("\n")
        )
    }

    /** 取 `marker` 之后第一对大括号里的内容（分支块）。 */
    private fun blockAfter(text: String, marker: String): String {
        val at = text.indexOf(marker)
        check(at >= 0) { "源码里找不到分支：$marker" }
        val open = text.indexOf('{', at)
        check(open >= 0) { "分支没有函数体：$marker" }
        var depth = 0
        for (i in open until text.length) {
            when (text[i]) {
                '{' -> depth++
                '}' -> {
                    depth--
                    if (depth == 0) return text.substring(open, i + 1)
                }
            }
        }
        error("分支大括号不配对：$marker")
    }

    @Test
    fun `引擎自挂断分支必须把麦克风意图清零`() {
        val block = blockAfter(source.readText(), "is VoiceEngine.Ui.Hangup ->")
        assertTrue(
            "Ui.Hangup 没有清 micWanted：服务端/引擎挂断后旋转会经快照自动重开麦",
            block.contains("micWanted = micIntentAfterHangup()"),
        )
    }

    @Test
    fun `用户挂断也走同一条意图裁决`() {
        val block = blockAfter(source.readText(), "fun hangup()")
        assertTrue(
            "用户挂断必须与引擎自挂断共用 micIntentAfterHangup()",
            block.contains("micWanted = micIntentAfterHangup()"),
        )
    }

    @Test
    fun `快照以麦克风意图为 mic 的唯一真源`() {
        assertTrue(
            "snapshot() 必须用 micWanted 构造 mic 字段（界面只认这个真源）",
            source.readText().contains("Snapshot(micWanted,"),
        )
    }
}
