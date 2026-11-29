package com.zhiqiu.voice.audio

/**
 * 采集链路自检快照（二期-1 前半：**只打日志、不切音频通道**）。
 *
 * 2026-11-08 拍板把 AEC 的验收判据从「声学效果达标」降级成「出问题能只靠日志定位」，
 * 所以真机排查时至少要能一眼看出四件事：这台机器有没有系统 AEC / 是不是降级成了裸 MIC /
 * 音频模式停在媒体还是通话 / 是不是外放。字段与 `docs/plans/2026-11-08-二期任务-候选清单.md`
 * 里列的日志字段一一对应。
 *
 * 纯数据 + 纯格式化，无 Android 依赖（JVM 可测）；碰 Android API 的部分在 [AudioProbe]。
 */
data class AudioSelfCheck(
    val model: String,
    val sdk: Int,
    val source: String,
    val aec: Boolean,
    val ns: Boolean,
    val agc: Boolean,
    val mode: String,
    val speaker: Boolean,
    val degrade: String? = null
) {
    fun line(): String = buildString {
        append("[自检] 采集 model=").append(model)
        append(" sdk=").append(sdk)
        append(" source=").append(source)
        if (!degrade.isNullOrBlank()) append("(降级:").append(degrade).append(')')
        append(" AEC=").append(yn(aec))
        append(" NS=").append(yn(ns))
        append(" AGC=").append(yn(agc))
        append(" mode=").append(mode)
        append(" 外放=").append(yn(speaker))
    }

    private fun yn(v: Boolean): String = if (v) "有" else "无"
}
