package com.zhiqiu.voice

/**
 * 服务端推来的媒体落盘命名（纯 Kotlin，无 Android 依赖，JVM 可测）。
 *
 * 为什么单独抽：`saveInbound` 里扩展名兜底、非法字符替换、长度截断原本与文件 IO 混排，
 * 文件名规则出错只会在真机上表现为「点不开/找不到」，无法回归。
 *
 * 现状语义（别顺手「优化」）：
 *  - 扩展名从原名取（`substringAfterLast('.')`），小写；原名没有扩展名按 [kind] 兜底
 *    （视频 mp4、其它 jpg）。
 *  - 安全名只留 `A-Za-z0-9._-`，其余逐字符替换为 `_`，截到 80；**空名**才用 kind 兜底。
 *    （非空名替换后至少有一个字符，不会是空白；历史上 `ifBlank {}` 因此看着像死分支，
 *      其实唯一入口是空名，这里显式写出来。）
 */
data class InboundName(
    val ext: String,
    val safeBase: String,
)

fun inboundName(name: String, kind: String): InboundName {
    val ext = name.substringAfterLast('.', "").lowercase().ifBlank {
        if (kind == "video") "mp4" else "jpg"
    }
    val safe = if (name.isBlank()) kind
    else name.replace(Regex("[^A-Za-z0-9._-]"), "_").take(80)
    return InboundName(ext, safe)
}
