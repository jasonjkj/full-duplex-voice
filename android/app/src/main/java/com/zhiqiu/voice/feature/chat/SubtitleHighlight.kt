package com.zhiqiu.voice.feature.chat

/** 高亮区间：闭开区间 [start, end)，直接喂 Spannable。 */
data class HighlightRange(val start: Int, val end: Int)

/**
 * 在整段回复正文里定位第 [index] 句的位置（逐句字幕高亮用）。
 *
 * 用「顺着正文往后找」而不是前缀和，因为气泡正文不一定等于所有句子的完整拼接：
 * 中途插入图片/视频时，前面的字已经被截走，只剩后半段。找不到的前句跳过，
 * 目标句找不到就返回 null —— 宁可不亮，也不能亮错行。
 */
fun sentenceRange(body: String, sentences: List<String>, index: Int): HighlightRange? {
    if (body.isEmpty() || index !in sentences.indices) return null
    val target = sentences[index].trim()
    if (target.isEmpty()) return null
    var cursor = 0
    for (k in 0..index) {
        val s = sentences[k].trim()
        if (s.isEmpty()) continue
        val at = body.indexOf(s, cursor)
        if (at < 0) {
            if (k == index) return null
            continue // 这句已被媒体插入截掉，不影响后面定位
        }
        if (k == index) return HighlightRange(at, at + s.length)
        cursor = at + s.length
    }
    return null
}
