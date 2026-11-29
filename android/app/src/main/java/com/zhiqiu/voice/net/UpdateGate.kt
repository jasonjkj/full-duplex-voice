package com.zhiqiu.voice.net

/**
 * 更新包判定与展示格式（纯 Kotlin，无 Android 依赖，JVM 可测）。
 *
 * 为什么单独抽：下载进度百分比、包大小文案、清单缺项原本散在 `downloadAndInstall` /
 * `UpdateChecker.download` 的 IO 代码里，除零边界与「缺 sha 一律拒绝」只能靠读代码确认。
 * 这里只出判定与格式，下载/安装/提示仍在调用方。
 */
enum class UpdateRequirement {
    /** 清单没给下载地址。 */
    APK_URL,

    /** 清单没给 SHA-256（唯一完整性凭据，空值绝不放行）。 */
    SHA256,
}

/** 下载进度百分比：总长未知/为 0 时按 0（不除零）；结果夹在 0..100，进度条不会越界。 */
fun downloadPercent(done: Long, total: Long): Int =
    if (total > 0) ((done * 100 / total).toInt()).coerceIn(0, 100) else 0

/** 包大小文案：一位小数 MB（与更新对话框一致）。 */
fun sizeMbText(size: Long): String = String.format("%.1f", size / 1048576.0)

/** 清单缺项。两项都缺就都报；现状只有这两项，别扩。 */
fun missingUpdateRequirements(info: UpdateInfo): Set<UpdateRequirement> = buildSet {
    if (info.apkUrl.isBlank()) add(UpdateRequirement.APK_URL)
    if (info.sha256.isBlank()) add(UpdateRequirement.SHA256)
}
