package com.zhiqiu.voice.audio

/**
 * 三档音频通道（2026-11-12 决策）：纯数据 + 纯映射，零 Android 依赖（JVM 可测）。
 *
 * 默认档 2026-11-13 由 `media` 改为 `comm_speaker`（外放常态，需要系统回声消除）；
 * 枚举构造默认仍留 `MEDIA`，供「认不出的配置」安全回落与单测使用。
 * 真机 A/B 口径见 `docs/plans/2026-11-12-音频通道三档开关-决策记录.md`。
 */
enum class AudioChannel(val key: String) {
    MEDIA("media"),
    COMM("comm"),
    COMM_SPEAKER("comm_speaker");

    val inCommunicationMode: Boolean get() = this != MEDIA
    val forceSpeakerphone: Boolean get() = this == COMM_SPEAKER

    companion object {
        /** 认不出的值一律回默认档：配置坏了也必须等于改造前。 */
        fun fromKey(raw: String?): AudioChannel =
            entries.firstOrNull { it.key == raw } ?: MEDIA
    }
}

data class AudioRoutePlan(
    val channel: AudioChannel = AudioChannel.MEDIA,
    val forceAec: Boolean = false,
) {
    companion object {
        fun from(channelKey: String?, forceAec: Boolean): AudioRoutePlan =
            AudioRoutePlan(AudioChannel.fromKey(channelKey), forceAec)
    }
}
