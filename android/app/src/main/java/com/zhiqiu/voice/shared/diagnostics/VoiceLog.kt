package com.zhiqiu.voice.shared.diagnostics

/**
 * 语音链路日志（内存环形缓冲）：给 App 里新加的「日志」页签用。
 *
 * 为什么要有它：真机断连时用户拿不到 logcat，只能看着「Socket closed」干瞪眼。
 * 把连接/握手/重连/服务端错误按时间线攒在这里，**一键复制/分享**就能发给开发者。
 *
 * 纪律：
 *  - 纯 Kotlin 无 Android 依赖（JVM 可测）；线程安全（引擎在 OkHttp 线程写）。
 *  - 永不落盘、永不外传：只在内存里，用户主动复制/分享才出去。
 *  - 不记 token（调用方负责脱敏）。
 */
object VoiceLog {

    // 2026-11-01 主人拍板：2000 条无限叠谁顶得住 → 500 条封顶（真机一次排查够用）。
    private const val MAX_LINES = 500

    /** 同一句话 1s 内重复只记第一条：状态轮询/预热刷屏不该把时间线淹了。 */
    private const val DEDUPE_MS = 1000L

    data class Line(val time: String, val text: String, val err: Boolean)

    private val buf = ArrayDeque<Line>()
    private val fmt = java.text.SimpleDateFormat("HH:mm:ss.SSS", java.util.Locale.US)
    private var lastText = ""
    private var lastErr = false
    private var lastAt = 0L

    /** 有新日志时回调（在写入线程里调，UI 自己 post 到主线程）。 */
    @Volatile
    var onChange: (() -> Unit)? = null

    fun log(text: String, err: Boolean = false) {
        val now = System.currentTimeMillis()
        synchronized(buf) {
            if (text == lastText && err == lastErr && now - lastAt < DEDUPE_MS) return
            lastText = text
            lastErr = err
            lastAt = now
            if (buf.size >= MAX_LINES) buf.removeFirst()
            buf.addLast(Line(now(), text, err))
        }
        onChange?.invoke()
    }

    fun snapshot(): List<Line> = synchronized(buf) { buf.toList() }

    fun clear() {
        synchronized(buf) {
            buf.clear()
            lastText = ""
            lastAt = 0L
        }
        onChange?.invoke()
    }

    /**
     * 纯文本形态（日志页 + 复制/分享用）：**最新在最上面**（2026-11-02 要求：
     * 排障第一眼要看到的永远是刚发生的那条，不该翻到底才知道）。
     * 每行 `HH:mm:ss.SSS  文本`，错误行加 `[E]`。
     */
    fun text(): String = snapshot().asReversed().joinToString("\n") { l ->
        if (l.err) "${l.time} [E] ${l.text}" else "${l.time} ${l.text}"
    }

    private fun now(): String = synchronized(fmt) { fmt.format(java.util.Date()) }
}
