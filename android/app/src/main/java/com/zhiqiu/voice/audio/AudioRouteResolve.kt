package com.zhiqiu.voice.audio

/**
 * 音频通道裁决（纯数据）：用户档位 × 是否有蓝牙通信设备 → 执行意图。
 *
 * 有 BT Hands-Free（MCP01 等）时一律走通信双工，并禁止强制免提——
 * 否则停在 A2DP / 被免提顶回手机喇叭，表现为「能播、麦不认」。
 * 详见 `docs/superpowers/specs/2026-12-02-蓝牙通信路由与MCP01双工-design.md`。
 */
enum class PlaybackUsage {
    MEDIA,
    VOICE_COMMUNICATION,
}

data class RouteIntent(
    val inCommunicationMode: Boolean,
    val forceSpeakerphone: Boolean,
    val preferBluetoothComm: Boolean,
    val playbackUsage: PlaybackUsage,
    val forceAec: Boolean,
)

object AudioRouteResolve {
    fun resolve(plan: AudioRoutePlan, bluetoothCommAvailable: Boolean): RouteIntent {
        if (bluetoothCommAvailable) {
            return RouteIntent(
                inCommunicationMode = true,
                forceSpeakerphone = false,
                preferBluetoothComm = true,
                playbackUsage = PlaybackUsage.VOICE_COMMUNICATION,
                // 会议音箱自带喇叭，回声必现：有 BT 时默认跟用户 forceAec（缺省已开）。
                forceAec = plan.forceAec,
            )
        }
        return RouteIntent(
            inCommunicationMode = plan.channel.inCommunicationMode,
            forceSpeakerphone = plan.channel.forceSpeakerphone,
            preferBluetoothComm = false,
            playbackUsage = PlaybackUsage.MEDIA,
            forceAec = plan.forceAec,
        )
    }
}
