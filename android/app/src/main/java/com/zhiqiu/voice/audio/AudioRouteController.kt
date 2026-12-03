package com.zhiqiu.voice.audio

import android.content.Context
import android.media.AudioDeviceCallback
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.media.audiofx.AcousticEchoCanceler
import android.os.Build
import android.os.Handler
import android.os.Looper

/**
 * 三档音频通道的执行壳：碰系统 API；「该切什么」的判定在 [AudioRoutePlan] + [AudioRouteResolve]。
 *
 * 动作边界：开麦前（enterCall）、采集建好（attachAec）、停麦（exitCall）、
 * 以及通话中改档 / 插拔蓝牙（update、设备回调）。不碰采集与播放本身；
 * 播放 USAGE 经 [onResolved] 交给上层改 [PcmPlayer]。
 */
class AudioRouteController(
    context: Context,
    private val log: (String, Boolean) -> Unit,
) {
    private val am = context.applicationContext
        .getSystemService(Context.AUDIO_SERVICE) as? AudioManager
    private val main = Handler(Looper.getMainLooper())

    @Volatile private var plan = AudioRoutePlan()
    @Volatile private var lastIntent: RouteIntent? = null
    private var inCall = false
    private var savedSpeaker: Boolean? = null
    private var sessionId = 0
    private var aec: AcousticEchoCanceler? = null
    private var aecReleaseFailed = false

    /** 本通是否真的改过全局通道；media 档全程 no-op，退出时也就不该复位。 */
    private var modeApplied = false
    private var scoStarted = false
    private var deviceCallbackRegistered = false
    /** 本通是否真的选中过蓝牙通信设备；只有选过才需要 clear，避免无故重置通话路由。 */
    private var commDeviceSelected = false

    /** 裁决变化时通知上层（改播放 USAGE 等）；可为空。 */
    var onResolved: ((RouteIntent) -> Unit)? = null

    fun currentIntent(): RouteIntent? = lastIntent

    private val deviceCallback = object : AudioDeviceCallback() {
        override fun onAudioDevicesAdded(addedDevices: Array<out AudioDeviceInfo>) {
            if (inCall) reapply("设备接入")
        }

        override fun onAudioDevicesRemoved(removedDevices: Array<out AudioDeviceInfo>) {
            if (inCall) reapply("设备拔出")
        }
    }

    /** 设置页改档：通话中立即生效；没通话只记下来，等下次开麦。 */
    fun update(next: AudioRoutePlan) {
        if (next == plan) return
        plan = next
        log("[通道] 档位=${plan.channel.key} AEC=${if (plan.forceAec) "开" else "关"}" +
            if (inCall) "（通话中，立即生效）" else "（下次开麦生效）", false)
        if (inCall) reapply("改档")
    }

    /** 开麦前调用：先切 mode / 通信设备，再建 AudioRecord（AEC 参考信号依赖 mode）。 */
    fun enterCall() {
        if (inCall) {
            log("[通道] enterCall 重复调用，忽略（已在通话中）", true)
            return
        }
        val m = am
        if (m == null) {
            log("[通道] enterCall 跳过：AudioManager 不可用", true)
            return
        }
        aecReleaseFailed = false
        savedSpeaker = m.isSpeakerphoneOn
        inCall = true
        registerDeviceCallback()
        applyRoute("进入通话")
    }

    /** 通话通道是否仍建立着（切页临时让出麦克风期间保持 true）。 */
    fun isInCall(): Boolean = inCall

    /** 临时让出麦克风（通话未结束）：只放掉本路 AEC/session，保留 mode/免提/通信设备。 */
    fun detachAec() {
        if (!inCall) return
        val sid = sessionId
        val hadAec = aec != null
        sessionId = 0
        releaseAec()
        aecReleaseFailed = false
        log("[通道] 临时让出麦克风，保留通话通道 AEC=${if (hadAec) "已释放" else "未启用"} session=$sid", false)
    }

    /** 采集已建好：force_aec 打开时按本路 session 建 AEC（失败只记日志，不阻断通话）。 */
    fun attachAec(id: Int) {
        sessionId = id
        if (!inCall) return
        if (id == 0) {
            if (effectiveForceAec()) log("[通道] AEC 未建：session=0（采集未就绪）", true)
            return
        }
        applyAec()
    }

    /** 停麦 / 挂断 / 断开：释放 AEC；本通改过通道才复位（media 档不允许碰系统全局状态）。 */
    fun exitCall() {
        if (!inCall) return
        inCall = false
        unregisterDeviceCallback()
        val sid = sessionId
        sessionId = 0
        val hadAec = aec != null
        releaseAec()
        val aecText = when {
            aecReleaseFailed -> "释放失败"
            hadAec -> "已释放"
            else -> "未启用"
        }
        aecReleaseFailed = false
        val needReset = modeApplied
        modeApplied = false
        clearCommunicationDevice()
        val m = am
        if (m == null) {
            log("[通道] 退出通话 跳过复位：AudioManager 不可用 session=$sid AEC=$aecText", true)
            lastIntent = null
            return
        }
        val restore = savedSpeaker
        savedSpeaker = null
        if (needReset) {
            try {
                if (restore != null) m.isSpeakerphoneOn = restore
                m.mode = AudioManager.MODE_NORMAL
            } catch (e: Exception) {
                log("[通道] 退出通话复位失败：${e.message}（其它 App 可能受影响）", true)
                lastIntent = null
                return
            }
        }
        val head = if (needReset) "退出通话 复位 mode=" else "退出通话 当前 mode="
        log("[通道] $head${modeName(m.mode)} 免提=${yn(m.isSpeakerphoneOn)}" +
            " AEC=$aecText session=$sid" +
            " | 结论: " + if (needReset) "全局模式已还原" else "媒体档未改通道，无需复位",
            false)
        lastIntent = null
        // 退出后播放回到媒体 USAGE，避免影响下一通前的提示音等。
        onResolved?.invoke(
            RouteIntent(
                inCommunicationMode = false,
                forceSpeakerphone = false,
                preferBluetoothComm = false,
                playbackUsage = PlaybackUsage.MEDIA,
                forceAec = false,
            )
        )
    }

    private fun reapply(why: String) {
        if (!inCall) return
        applyRoute(why)
        applyAec()
    }

    private fun applyRoute(why: String) {
        val m = am ?: return
        val bt = bluetoothCommAvailable()
        val intent = AudioRouteResolve.resolve(plan, bt)
        lastIntent = intent
        onResolved?.invoke(intent)

        val wantComm = intent.inCommunicationMode
        if (!wantComm && !modeApplied) {
            log("[通道] $why 档位=${plan.channel.key} BT通信=${yn(bt)} | 结论: 媒体档维持现状", false)
            return
        }
        try {
            m.mode = if (wantComm) AudioManager.MODE_IN_COMMUNICATION
            else AudioManager.MODE_NORMAL
            modeApplied = wantComm
            // 先定通信设备再设免提：Android 12+ 清设备会重裁默认路由（听筒），
            // 免提标志若在前面设会被压掉，表现为「免提=开但声音极小」。
            applyCommunicationDevice(intent.preferBluetoothComm)
            m.isSpeakerphoneOn = if (intent.forceSpeakerphone) true
            else (savedSpeaker ?: false)
        } catch (e: Exception) {
            log("[通道] 切 mode / 免提 / 通信设备失败：${e.message}（缺权限？）", true)
        }
        log("[通道] $why 档位=${plan.channel.key} mode=${modeName(m.mode)}" +
            " 免提=${yn(m.isSpeakerphoneOn)} BT通信=${yn(bt)}" +
            " preferBt=${yn(intent.preferBluetoothComm)}" +
            " 设备=${commDeviceName(m)}" +
            " usage=${intent.playbackUsage.name} AEC=${aecState()}" +
            " | 结论: " + if (bt) "蓝牙 Hands-Free 双工" else if (wantComm) "已按档位切通道" else "媒体档",
            false)
    }

    private fun bluetoothCommAvailable(): Boolean {
        val m = am ?: return false
        return try {
            if (Build.VERSION.SDK_INT >= 31) {
                m.availableCommunicationDevices.any { isBluetoothComm(it) }
            } else {
                @Suppress("DEPRECATION")
                m.getDevices(AudioManager.GET_DEVICES_OUTPUTS).any { isBluetoothComm(it) } ||
                    m.getDevices(AudioManager.GET_DEVICES_INPUTS).any { isBluetoothComm(it) }
            }
        } catch (e: SecurityException) {
            log("[通道] 枚举通信设备被拒：${e.message}（缺 BLUETOOTH_CONNECT？）", true)
            false
        } catch (e: Exception) {
            log("[通道] 枚举通信设备失败：${e.message}", true)
            false
        }
    }

    private fun applyCommunicationDevice(prefer: Boolean) {
        val m = am ?: return
        if (!prefer) {
            // 没选过蓝牙就什么都不做：无条件 clear 会让系统重裁到听筒（免提档变小）。
            if (commDeviceSelected) clearCommunicationDevice()
            return
        }
        try {
            if (Build.VERSION.SDK_INT >= 31) {
                val target = m.availableCommunicationDevices.firstOrNull { isBluetoothComm(it) }
                if (target == null) {
                    log("[通道] 无可用蓝牙通信设备可 setCommunicationDevice", true)
                    return
                }
                val ok = m.setCommunicationDevice(target)
                commDeviceSelected = ok
                log("[通道] setCommunicationDevice type=${deviceTypeName(target.type)} ok=$ok", !ok)
            } else {
                @Suppress("DEPRECATION")
                run {
                    if (!m.isBluetoothScoOn) {
                        m.startBluetoothSco()
                        scoStarted = true
                    }
                    m.isBluetoothScoOn = true
                    commDeviceSelected = true
                    log("[通道] startBluetoothSco（API<31）", false)
                }
            }
        } catch (e: SecurityException) {
            log("[通道] 选通信设备被拒：${e.message}（缺 BLUETOOTH_CONNECT？）", true)
        } catch (e: Exception) {
            log("[通道] 选通信设备失败：${e.message}", true)
        }
    }

    private fun clearCommunicationDevice() {
        val m = am ?: return
        commDeviceSelected = false
        try {
            if (Build.VERSION.SDK_INT >= 31) {
                m.clearCommunicationDevice()
            }
            if (scoStarted || (Build.VERSION.SDK_INT < 31 && m.isBluetoothScoOn)) {
                @Suppress("DEPRECATION")
                run {
                    m.isBluetoothScoOn = false
                    m.stopBluetoothSco()
                }
                scoStarted = false
            }
        } catch (e: Exception) {
            log("[通道] clearCommunicationDevice 失败：${e.message}", true)
        }
    }

    private fun registerDeviceCallback() {
        val m = am ?: return
        if (deviceCallbackRegistered) return
        try {
            m.registerAudioDeviceCallback(deviceCallback, main)
            deviceCallbackRegistered = true
        } catch (e: Exception) {
            log("[通道] 注册设备回调失败：${e.message}", true)
        }
    }

    private fun unregisterDeviceCallback() {
        val m = am ?: return
        if (!deviceCallbackRegistered) return
        try {
            m.unregisterAudioDeviceCallback(deviceCallback)
        } catch (e: Exception) {
            log("[通道] 注销设备回调失败：${e.message}", true)
        }
        deviceCallbackRegistered = false
    }

    private fun effectiveForceAec(): Boolean =
        lastIntent?.forceAec ?: plan.forceAec

    private fun applyAec() {
        val intent = lastIntent ?: AudioRouteResolve.resolve(plan, bluetoothCommAvailable())
        if (!intent.inCommunicationMode) {
            if (intent.forceAec && aec == null) log("[通道] AEC 跳过：媒体档无参考信号", false)
            releaseAec()
            return
        }
        if (!intent.forceAec) {
            releaseAec()
            return
        }
        val id = sessionId
        if (id == 0 || aec != null) return
        try {
            if (!AcousticEchoCanceler.isAvailable()) {
                log("[通道] 系统 AEC 不可用（设备不支持），继续通话", true)
                return
            }
            val fx = AcousticEchoCanceler.create(id)
            if (fx == null) {
                log("[通道] AEC create 返回 null（session=$id），继续通话", true)
                return
            }
            aec = fx
            fx.enabled = true
            if (!fx.enabled) {
                log("[通道] AEC 启用失败：enabled=false，继续通话", true)
                releaseAec()
            } else {
                log("[通道] AEC 已启用 session=$id", false)
            }
        } catch (e: Exception) {
            log("[通道] AEC 启用失败：${e.message}，继续通话", true)
        }
    }

    private fun releaseAec() {
        val fx = aec ?: return
        aec = null
        try {
            fx.enabled = false
            fx.release()
        } catch (e: Exception) {
            aecReleaseFailed = true
            log("[通道] AEC 释放失败：${e.message}", true)
        }
    }

    private fun aecState(): String = when {
        aecReleaseFailed -> "释放失败"
        aec != null -> "已启用"
        effectiveForceAec() -> "未启用"
        else -> "关"
    }

    private fun modeName(mode: Int): String = when (mode) {
        AudioManager.MODE_NORMAL -> "NORMAL"
        AudioManager.MODE_IN_COMMUNICATION -> "IN_COMMUNICATION"
        AudioManager.MODE_IN_CALL -> "IN_CALL"
        AudioManager.MODE_RINGTONE -> "RINGTONE"
        else -> "mode$mode"
    }

    private fun yn(v: Boolean): String = if (v) "开" else "关"

    /** 系统当前实际选中的通信设备（排障用：免提标志为开但路由到听筒时一眼可见）。 */
    private fun commDeviceName(m: AudioManager): String = try {
        if (Build.VERSION.SDK_INT >= 31) {
            m.communicationDevice?.let { deviceTypeName(it.type) } ?: "默认"
        } else {
            @Suppress("DEPRECATION")
            if (m.isBluetoothScoOn) "BT_SCO" else "默认"
        }
    } catch (e: Exception) {
        "?"
    }

    companion object {
        fun isBluetoothComm(info: AudioDeviceInfo): Boolean = when (info.type) {
            AudioDeviceInfo.TYPE_BLUETOOTH_SCO,
            AudioDeviceInfo.TYPE_BLE_HEADSET,
            AudioDeviceInfo.TYPE_BLE_SPEAKER -> true
            else -> false
        }

        fun deviceTypeName(type: Int): String = when (type) {
            AudioDeviceInfo.TYPE_BLUETOOTH_SCO -> "BT_SCO"
            AudioDeviceInfo.TYPE_BLE_HEADSET -> "BLE_HEADSET"
            AudioDeviceInfo.TYPE_BLE_SPEAKER -> "BLE_SPEAKER"
            AudioDeviceInfo.TYPE_BUILTIN_SPEAKER -> "SPEAKER"
            AudioDeviceInfo.TYPE_BUILTIN_EARPIECE -> "EARPIECE"
            else -> "type$type"
        }
    }
}
