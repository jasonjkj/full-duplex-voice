package com.zhiqiu.voice.common.listener

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

/**
 * 剥离 Kotlin 注释：行注释（双斜杠）与块注释（斜杠星号包裹）。
 *
 * **长度与行号保持不变**：注释字符替换成空格、换行原样保留，所以剥离后的下标/行号
 * 与真实文件一一对应，报错仍能指到具体文件与行号。
 *
 * 字符串 / 字符字面量里的斜杠斜杠、斜杠星号不是注释（否则 `"http://..."` 会被吃掉）；
 * 三引号 raw string 整段跳过。
 */
internal fun stripComments(src: String): String {
    val out = StringBuilder(src.length)
    var i = 0
    while (i < src.length) {
        when {
            src.startsWith("\"\"\"", i) -> {
                val close = src.indexOf("\"\"\"", i + 3)
                val stop = if (close < 0) src.length else close + 3
                out.append(src, i, stop)
                i = stop
            }
            src[i] == '"' || src[i] == '\'' -> {
                val quote = src[i]
                var j = i + 1
                while (j < src.length) {
                    if (src[j] == '\\') { j += 2; continue }
                    if (src[j] == quote) { j++; break }
                    j++
                }
                val stop = minOf(j, src.length)
                out.append(src, i, stop)
                i = stop
            }
            src.startsWith("//", i) -> {
                while (i < src.length && src[i] != '\n') { out.append(' '); i++ }
            }
            src.startsWith("/*", i) -> {
                while (i < src.length && !src.startsWith("*/", i)) {
                    out.append(if (src[i] == '\n') '\n' else ' ')
                    i++
                }
                repeat(2) { if (i < src.length) { out.append(' '); i++ } }   // 吃掉 `*/`
            }
            else -> { out.append(src[i]); i++ }
        }
    }
    return out.toString()
}

/**
 * 收口⑤「注册了忘解绑」的**契约测试**（静态校验，不依赖真机）。
 *
 * 2026-11-05 审计收紧后有四道防线：
 *  1. 每个页面 Binder 实现 [PageBinder]，且 **detach 函数体里真的调了 `scope.detach()`**
 *     —— 只看声明行会让「函数体空着」蒙混过关；
 *  2. `src/main/java/` 下所有监听注册 / `view.post` 必须由 `scope.guard`（或同义闸门）包住，
 *     或在下方白名单里写明为什么不需要解绑 —— 覆盖面从「文件名」扩到「目录 + 内容特征」；
 *  3. Binder 里交给 Adapter 的具名回调（`onClick = ...`）必须是 guard 包装
 *     —— 防止「把 `scope.guard` 改成裸 lambda，测试仍全绿」；
 *  4. 每个 `*Binder.kt` 的类名必须出现在宿主的 `binders.bind { X(...) }` 工厂注册里
 *     —— 构造与入册一步，防止「构造了却没入册」。
 *
 * 2026-11-05 第二轮（变异实测后）收紧：
 *  5. 所有检查**先剥离 Kotlin 注释再匹配**。此前「把 guard 写在块注释里」、
 *     「把 detach 调用整行注释掉」都能让裸 lambda / 空函数体洗绿（实测变异存活），
 *     这是「注释等于代码」的漏洞。
 *  6. guard 必须出现在**调用实参 / 初始化式**里（配对扫描到闭合括号），
 *     不再是「同一行任意位置出现 `guard` 就算」——注释被剥掉后这条才真正生效。
 *
 * 路径解析：从 `user.dir` 逐级向上找 `app/src/main/java/...` 或 `android/app/src/main/java/...`，
 * 仓库根、`android/`、`android/app`、`/tmp` 干净 clone 都能命中；**找不到就红**，绝不静默扫空集。
 */
class PageBinderContractTest {

    private val sourceRoot: File = findSourceRoot()

    private fun findSourceRoot(): File {
        val start = File(System.getProperty("user.dir") ?: ".").absoluteFile
        val anchors = generateSequence(start) { it.parentFile }.distinct()
        val tried = mutableListOf<String>()
        for (anchor in anchors) {
            for (rel in listOf(
                "app/src/main/java/com/zhiqiu/voice",
                "android/app/src/main/java/com/zhiqiu/voice",
            )) {
                val candidate = File(anchor, rel)
                tried.add(candidate.path)
                if (candidate.isDirectory) return candidate
            }
        }
        error(
            "找不到 Android 源码根（user.dir=${System.getProperty("user.dir")}）；已尝试：\n" +
                tried.joinToString("\n")
        )
    }

    private fun pageBinders(): List<File> =
        sourceRoot.walkTopDown()
            .filter { it.isFile && it.name.endsWith("Binder.kt") && it.name != "PageBinder.kt" }
            .sortedBy { it.name }
            .toList()

    /** 源码根下全部 Kotlin 文件（内容特征扫描面）。 */
    private fun allSources(): List<File> =
        sourceRoot.walkTopDown()
            .filter { it.isFile && it.name.endsWith(".kt") }
            .sortedBy { it.path }
            .toList()

    // ------------------------------------------------------------ 文本定位工具

    private fun lineOf(text: String, offset: Int): Int {
        var line = 1
        for (k in 0 until minOf(offset, text.length)) if (text[k] == '\n') line++
        return line
    }

    private fun lineText(text: String, lineNo: Int): String =
        text.lineSequence().elementAtOrNull(lineNo - 1).orEmpty()

    /** 跳过字符串 / 字符字面量（含转义与 raw string），返回闭合引号之后的偏移。 */
    private fun skipLiteral(text: String, at: Int): Int {
        if (text.startsWith("\"\"\"", at)) {
            val close = text.indexOf("\"\"\"", at + 3)
            return if (close < 0) text.length else close + 3
        }
        val quote = text[at]
        var j = at + 1
        while (j < text.length) {
            if (text[j] == '\\') { j += 2; continue }
            if (text[j] == quote) return j + 1
            j++
        }
        return text.length
    }

    /**
     * 从 `from` 起找到第一个开括号并**配对扫描**到闭合处，返回表达式结束偏移（不含）。
     *
     * 用来判「调用实参 / 初始化式里到底有没有 guard」：
     * `setOnClickListener(scope.guard { ... })` 返回整个实参，`setOnClickListener { ... }` 返回 lambda；
     * 同一行别处（或注释里）出现 guard 一概不算。扫到行尾仍无开括号（如 `onXxx = null`）返回 null。
     */
    private fun exprEnd(text: String, from: Int): Int? {
        var i = from
        while (i < text.length) {
            when (text[i]) {
                '"', '\'' -> i = skipLiteral(text, i)
                '(', '{' -> return closeOf(text, i)
                '\n' -> return null
                else -> i++
            }
        }
        return null
    }

    private fun closeOf(text: String, openAt: Int): Int? {
        val open = text[openAt]
        val close = if (open == '(') ')' else '}'
        var depth = 0
        var j = openAt
        while (j < text.length) {
            val c = text[j]
            if (c == '"' || c == '\'') { j = skipLiteral(text, j); continue }
            if (c == open) depth++
            else if (c == close) {
                depth--
                if (depth == 0) return j + 1
            }
            j++
        }
        return null
    }

    // ------------------------------------------------------------ 防线 1：detach 函数体

    /**
     * 剥注释工具自身的守卫：长度/行号不变、字符串里的 `//` 不被吃掉。
     * 这个工具错了，上面四道防线会一起失灵（而且失灵的方向是「静默变绿」）。
     */
    @Test
    fun `注释被剥离，字符串里的双斜杠与行号下标保持`() {
        val src = listOf(
            "val a = 1 // scope.guard",
            "val url = \"http://example.com/x\" // 尾注释",
            "/* scope.detach()",
            "   仍在块注释内 */",
            "val b = 2",
        ).joinToString("\n")
        val out = stripComments(src)
        assertEquals("剥离前后长度必须一致（下标/行号才能对齐）", src.length, out.length)
        assertEquals("行数必须一致", src.lineSequence().count(), out.lineSequence().count())
        assertFalse("注释里的 guard 不算代码", out.contains("scope.guard"))
        assertFalse("注释里的 detach 不算代码", out.contains("scope.detach()"))
        assertTrue("字符串里的 // 不是注释", out.contains("http://example.com/x"))
        assertEquals("val a = 1", out.lineSequence().elementAt(0).trimEnd())
        assertTrue("块注释整行被抹掉", out.lineSequence().elementAt(2).isBlank())
        assertEquals("块注释之后的行号不变", "val b = 2", out.lineSequence().elementAt(4))
    }

    @Test
    fun `每个 Binder 都实现 PageBinder 且 detach 函数体真的解绑 scope`() {
        val files = pageBinders()
        assertTrue("没扫到任何页面 Binder（路径=${sourceRoot.path}）", files.isNotEmpty())
        val problems = files.mapNotNull { f ->
            val text = stripComments(f.readText())
            val at = text.indexOf("override fun detach()")
            val body = detachBody(text)
            when {
                !text.contains(": PageBinder") -> "${f.name}：未实现 PageBinder"
                at < 0 || body == null -> "${f.name}：没有 override fun detach()"
                !body.contains("scope.detach()") ->
                    "${f.name} 第 ${lineOf(text, at)} 行：detach 函数体里没有 scope.detach()（注释不算调用）"
                else -> null
            }
        }
        assertEquals(
            "以下 Binder 未满足解绑契约：\n" + problems.joinToString("\n"),
            emptyList<String>(),
            problems,
        )
    }

    /** 取 `override fun detach()` 的函数体（大括号配对）；找不到返回 null。 */
    private fun detachBody(text: String): String? {
        val at = text.indexOf("override fun detach()")
        if (at < 0) return null
        val open = text.indexOf('{', at)
        if (open < 0) return null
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
        return null
    }

    // ------------------------------------------------------------ 防线 2/3：内容特征

    /** 监听注册 / 主线程投递：这些写法是会「活过页面」的引用。 */
    private val registerCall = Regex("setOn\\w*Listener\\s*[({]|\\.post\\s*[({]|addTextChangedListener\\s*[({]")

    /** `setOnXxxListener(null)` 是摘监听，不是注册。 */
    private val unregisterCall = Regex("setOn\\w*Listener\\(null\\)")

    /** 同义闸门：Binder 内部的 `scope.guard`，或自带 `scope.alive` 判断的封装。 */
    private val guardedWrappers = listOf("scope.guard", "editorGuard", "itemClick")

    private data class Allowed(val file: String, val marker: String, val reason: String)

    /**
     * 显式白名单：每条都写「为什么不需要解绑」。新增项必须给出同样具体的理由，
     * 不许写「无关」这种空话（审计会按这里逐条复核）。
     */
    private val allowed = listOf(
        Allowed(
            "VoiceEngine.kt", "main.post {",
            "引擎把 Ui 事件投主线程：Handler 属引擎生命周期，release 时清空回调，不绑定页面",
        ),
        Allowed(
            "VoiceService.kt", "mainHandler.post {",
            "网络回调切主线程：Handler 属服务生命周期，onDestroy 里 removeCallbacks，不持页面",
        ),
        Allowed(
            "AudioFocusGate.kt", "setOnAudioFocusChangeListener(",
            "音频焦点监听由 VoiceService 持有：服务销毁时 abandon/release，不绑定 Activity",
        ),
        Allowed(
            "CrashActivity.kt", "setOnClickListener {",
            "崩溃页是独立 Activity：控件随页面销毁，不存在跨页面生命周期",
        ),
        Allowed(
            "PcmPlayer.kt", "setOnCompletionListener {",
            "播放器完成回调：PcmPlayer 由服务 release，回调只含 CountDownLatch，不含页面引用",
        ),
        Allowed(
            "PcmPlayer.kt", "setOnErrorListener {",
            "播放器错误回调：同上，PcmPlayer 随服务销毁",
        ),
        Allowed(
            "MainActivity.kt", "setOnMenuItemClickListener {",
            "宿主壳层工具栏：控件随 Activity 销毁，没有跨重建留存",
        ),
        Allowed(
            "MainActivity.kt", "setOnItemSelectedListener {",
            "宿主壳层底部导航：同上，Activity 销毁即回收",
        ),
        Allowed(
            "MainActivity.kt", "llBusy.setOnClickListener {",
            "宿主状态条「被占恢复」：activity_main 布局控件，不属对话页 Binder；随 Activity 销毁",
        ),
        Allowed(
            "MainActivity.kt", "popup.setOnMenuItemClickListener {",
            "档位/音色弹窗：生命周期跟随当前 Activity，弹窗关闭即丢弃",
        ),
        Allowed(
            "MainActivity.kt", "callActionView()?.setOnClickListener {",
            "标题栏通话键（menu actionLayout，视图不属对话页 Binder）：随 Activity 销毁",
        ),
        Allowed(
            "LogsBinder.kt", "svLogs.post {",
            "日志页滚动到顶：View 局部排队，不注册监听、不持 host 状态",
        ),
        Allowed(
            "ChatRenderer.kt", "rv.post {",
            "对话页贴底滚动：View 局部排队，scrollPending 自复位，不注册监听",
        ),
        Allowed(
            "ChatBinder.kt", "addTextChangedListener(",
            "输入框 TextWatcher：登记后在 scope.onDetach 里 removeTextChangedListener",
        ),
        Allowed(
            "ChatBinder.kt", "adapter.onOpenFile = {",
            "adapter 回调：只在 adapter 绑定期被调用，detach 里置 null",
        ),
        Allowed(
            "SessionAdapter.kt", "setOnClickListener {",
            "列表行内点击：每次 bind 重设，随 rvSessions.adapter = null 整体丢弃（回调实参由 Binder 的 scope.guard 包住）",
        ),
        Allowed(
            "ChatAdapter.kt", "setOnClickListener(open)",
            "气泡行内打开媒体：每次 bind 先置 null，随 rvChat.adapter = null 丢弃",
        ),
        Allowed(
            "ChatAdapter.kt", "setOnClickListener {",
            "视频气泡行内点击：同上，随 adapter 丢弃",
        ),
        Allowed(
            "ChatAdapter.kt", "iv.post {",
            "后台线程回填图片：以 iv.tag 防重绑，不注册监听、不持 host",
        ),
    )

    @Test
    fun `监听注册与 view post 必须由 guard 包住或在白名单里`() {
        val problems = mutableListOf<String>()
        allSources().forEach { f ->
            val text = stripComments(f.readText())
            registerCall.findAll(text).forEach reg@{ m ->
                val lineNo = lineOf(text, m.range.first)
                val line = lineText(text, lineNo)
                if (unregisterCall.containsMatchIn(line)) return@reg
                // guard 必须在「这次调用的实参」里；同行别处或注释里出现不算
                val end = exprEnd(text, m.range.first)
                val expr = if (end == null) "" else text.substring(m.range.first, end)
                if (guardedWrappers.any { expr.contains(it) }) return@reg
                val ok = allowed.any { it.file == f.name && line.contains(it.marker) }
                if (!ok) problems.add("${f.name} 第 $lineNo 行：${line.trim()}")
            }
        }
        assertEquals(
            "以下监听注册 / view.post 既不在 scope.guard 内，也不在白名单：\n" +
                problems.joinToString("\n"),
            emptyList<String>(),
            problems,
        )
    }

    private val namedCallback = Regex("(?<![A-Za-z])on[A-Z]\\w*\\s*=")

    @Test
    fun `Binder 交给 Adapter 的具名回调必须是 guard 包装`() {
        val problems = mutableListOf<String>()
        pageBinders().forEach { f ->
            val text = stripComments(f.readText())
            namedCallback.findAll(text).forEach cb@{ m ->
                val lineNo = lineOf(text, m.range.first)
                val line = lineText(text, lineNo)
                // `= null` 是 detach 里的摘回调，不是注册
                if (line.trim().endsWith("= null")) return@cb
                // 只认初始化式里的 guard：裸 lambda 必须红
                val end = exprEnd(text, m.range.last + 1)
                val expr = if (end == null) "" else text.substring(m.range.last + 1, end)
                if (guardedWrappers.any { expr.contains(it) }) return@cb
                val ok = allowed.any { it.file == f.name && line.contains(it.marker) }
                if (!ok) problems.add("${f.name} 第 $lineNo 行：${line.trim()}")
            }
        }
        assertEquals(
            "以下 Adapter 回调没有 guard 包装（页面销毁后仍可能被 invoke）：\n" +
                problems.joinToString("\n"),
            emptyList<String>(),
            problems,
        )
    }

    // ------------------------------------------------------------ 防线 4：工厂注册锚定

    @Test
    fun `每个 Binder 类名都出现在宿主的工厂注册里`() {
        val host = File(sourceRoot, "MainActivity.kt")
        assertTrue("找不到宿主 MainActivity.kt：${host.path}", host.isFile)
        // 注释里的 `binders.register(...)` / `binders.bind { X(...) }` 都不算数
        val text = stripComments(host.readText())
        assertFalse(
            "仍在使用 binders.register(...)：改回 binders.bind { X(...) } 工厂注册",
            text.contains("binders.register("),
        )
        val problems = pageBinders().mapNotNull { f ->
            val cls = f.nameWithoutExtension
            val anchored = Regex(
                "binders\\.bind\\s*\\{\\s*" + Regex.escape(cls) + "\\s*\\("
            ).containsMatchIn(text)
            if (anchored) null else "$cls：MainActivity 里没有 binders.bind { $cls(...) }"
        }
        assertEquals(
            "以下 Binder 没有经工厂注册入册（构造了却忘了解绑）：\n" + problems.joinToString("\n"),
            emptyList<String>(),
            problems,
        )
    }
}
