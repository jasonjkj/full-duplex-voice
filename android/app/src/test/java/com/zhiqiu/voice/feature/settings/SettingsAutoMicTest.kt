package com.zhiqiu.voice.feature.settings

import com.zhiqiu.voice.common.listener.stripComments
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/**
 * 语义契约：**关掉「自动连麦」= 只关掉「下次连接自动开麦」，不挂断当前通话、不动麦克风开关**。
 *
 * ## 为什么要有这条测试（2026-11-06）
 * `swAutoMic` 曾带一个 `after` 回调：关掉开关且当前麦开着就 `setCalling(false)` ——
 * 等于「改一个下次连接的默认值」顺手把正在进行的通话挂了。与 `swAutoConnect`
 * （打开 App 自动连服务，改它从不挂断）语义也不一致。本测试钉住删掉后的形状。
 *
 * ## 覆盖到哪、没覆盖到哪（不假装）
 * 覆盖（源码结构断言，JVM 可跑）：
 *  - `bindSwitch(b.swAutoMic, ...)` 只有 3 个实参、没有尾随 lambda（副作用回调已移除）；
 *  - 全文件只有**一处** `.setCalling(`，且落在 `swMic` 的监听里，不在 `swAutoMic` 段；
 *  - `bindSwitch` 仍保留落盘（`putBoolean(key, checked)`）与 `applyServicePrefs()`；
 *  - `bindSwitch` 不再接受 per-switch 副作用回调参数（`after`）。
 * 未覆盖：
 *  - **运行时真实点击后的 SharedPreferences 值与开关 UI 状态**：本工程没有 Robolectric
 *    （`app/build.gradle` 只有 junit + json），`MaterialSwitch` / `Context` 无法在 JVM 实例化，
 *    这里钉的是源码形状，不是点击后的行为；真机未验。
 */
class SettingsAutoMicTest {

    private val binderSrc: String = run {
        val start = File(System.getProperty("user.dir") ?: ".").absoluteFile
        val candidate = generateSequence(start) { it.parentFile }
            .map { File(it, "src/main/java/com/zhiqiu/voice/feature/settings/SettingsBinder.kt") }
            .firstOrNull { it.isFile }
            ?: error("找不到 SettingsBinder.kt（user.dir=${System.getProperty("user.dir")}）")
        stripComments(candidate.readText())
    }

    /** 取 `marker` 起那次调用的完整实参文本（括号配对），含外层括号。 */
    private fun callText(marker: String): String {
        val at = binderSrc.indexOf(marker)
        assertTrue("找不到调用：$marker", at >= 0)
        val open = binderSrc.indexOf('(', at)
        assertTrue("找不到调用括号：$marker", open >= 0)
        var depth = 0
        var i = open
        while (i < binderSrc.length) {
            when (binderSrc[i]) {
                '(' -> depth++
                ')' -> {
                    depth--
                    if (depth == 0) return binderSrc.substring(open, i + 1)
                }
            }
            i++
        }
        error("括号不配对：$marker")
    }

    /** 取以 `header` 开头的函数体（从第一个 `{` 到配对的 `}`）。 */
    private fun fnBody(header: String): String {
        val at = binderSrc.indexOf(header)
        assertTrue("找不到函数：$header", at >= 0)
        val open = binderSrc.indexOf('{', at)
        assertTrue("找不到函数体：$header", open >= 0)
        var depth = 0
        var i = open
        while (i < binderSrc.length) {
            when (binderSrc[i]) {
                '{' -> depth++
                '}' -> {
                    depth--
                    if (depth == 0) return binderSrc.substring(open, i + 1)
                }
            }
            i++
        }
        error("大括号不配对：$header")
    }

    /** 顶层实参个数（按顶层逗号切；忽略字符串/嵌套括号内的逗号）。 */
    private fun argCount(call: String): Int {
        val inner = call.removeSurrounding("(", ")")
        if (inner.isBlank()) return 0
        var depth = 0
        var count = 1
        var inLiteral = false
        var quote = ' '
        inner.forEach { c ->
            when {
                inLiteral -> if (c == quote) inLiteral = false
                c == '"' || c == '\'' -> { inLiteral = true; quote = c }
                c == '(' || c == '{' -> depth++
                c == ')' || c == '}' -> depth--
                c == ',' && depth == 0 -> count++
            }
        }
        return count
    }

    @Test
    fun `关自动连麦不再带副作用回调`() {
        val call = callText("bindSwitch(b.swAutoMic")
        assertFalse("自动连麦开关不许再挂 after 回调：$call", call.contains("{"))
        assertEquals("自动连麦开关只应传 (开关, 键, 当前值)：$call", 3, argCount(call))
        assertFalse("自动连麦开关不许再碰麦克风状态：$call", call.contains("micOn("))
        assertFalse("自动连麦开关不许挂断通话：$call", call.contains("setCalling("))
    }

    @Test
    fun `全文件只有麦克风开关能改通话状态`() {
        val calls = Regex("\\.setCalling\\(").findAll(binderSrc).map { it.range.first }.toList()
        assertEquals("只允许麦克风开关这一处调用 setCalling", 1, calls.size)

        val micSwitch = binderSrc.indexOf("b.swMic.setOnCheckedChangeListener")
        val autoMic = binderSrc.indexOf("bindSwitch(b.swAutoMic")
        val nextSwitch = binderSrc.indexOf("bindSwitch(b.swTone")
        assertTrue("前提：麦克风开关监听必须存在", micSwitch >= 0)
        assertTrue("前提：自动连麦开关必须存在", autoMic >= 0)
        assertTrue("前提：自动连麦之后还有其它开关", nextSwitch > autoMic)
        assertTrue("setCalling 必须落在麦克风开关监听里", calls[0] in micSwitch until autoMic)
        assertFalse(
            "自动连麦那一段（含到下一个开关之间）不许出现 setCalling",
            binderSrc.substring(autoMic, nextSwitch).contains("setCalling(")
        )
    }

    @Test
    fun `自动连麦仍然落盘并在保存后应用`() {
        val body = fnBody("private fun bindSwitch(")
        assertTrue("必须继续写盘：$body", body.contains("putBoolean(key, checked)"))
        assertTrue("必须继续触发应用：$body", body.contains("applyServicePrefs()"))
        assertFalse(
            "bindSwitch 不应再接受 per-switch 副作用回调（否则又会挂回挂断联动）",
            body.contains("after")
        )
    }

    @Test
    fun `自动连麦与自动连服务语义对齐`() {
        val autoConnect = callText("bindSwitch(b.swAutoConnect")
        val autoMic = callText("bindSwitch(b.swAutoMic")
        assertEquals("两个开关都只传 3 个实参", argCount(autoConnect), argCount(autoMic))
        listOf(autoConnect to "自动连服务", autoMic to "自动连麦").forEach { (call, name) ->
            assertFalse("$name 不许带副作用回调：$call", call.contains("{"))
            assertFalse("$name 不许直接改通话状态：$call", call.contains("setCalling("))
        }
    }
}
