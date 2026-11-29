package com.zhiqiu.voice.shared.status

/**
 * 外壳状态条文本选择（纯 Kotlin，无 Android 依赖，JVM 可测）。
 *
 * 为什么单独抽：`applyStatus` 里「固定文案（带/不带参数）→ 轮次文案 → 什么都不做」
 * 的三级选择与 getString / 读屏播报混排，优先级只能靠读代码确认。
 * 这里只选文本形态，取字符串与播报仍在 Activity。
 */
sealed interface StatusLine {
    /** 固定文案 + 参数（如「重连第 N 次」）。 */
    data class ArgText(val textRes: Int, val arg: Int) : StatusLine

    /** 固定文案。 */
    data class Text(val textRes: Int) : StatusLine

    /** 轮次态：交给对话页文案（思考秒表 / 打断提示）。 */
    data object Turn : StatusLine

    /** 无文案：整条状态栏不更新，连读屏播报也不发。 */
    data object None : StatusLine
}

/** 状态条文本选择：固定文案优先（带参数优先），其次轮次态，最后什么都不做。 */
fun statusLine(status: UiCommand.Status?, isTurn: Boolean): StatusLine = when {
    status != null && status.arg != null -> StatusLine.ArgText(status.text, status.arg)
    status != null -> StatusLine.Text(status.text)
    isTurn -> StatusLine.Turn
    else -> StatusLine.None
}
