package com.zhiqiu.voice.audio

import android.content.Context
import android.media.AudioManager
import android.media.audiofx.AcousticEchoCanceler

/**
 * 三档音频通道的执行壳：碰系统 API；「该切什么」的判定全在 [AudioRoutePlan]。
 *
 * 动作边界：开麦前（enterCall）、采集建好（attachAec）、停麦（exitCall）、
 * 以及通话中改档（update）。不碰采集与播放本身。
 */
class AudioRouteController(
    context: Context,
    private val log: (String, Boolean) -> Unit,
) {
    private val am = context.applicationContext
        .getSystemService(Context.AUDIO_SERVICE) as? AudioManager

    @Volatile private var plan = AudioRoutePlan()
    private var inCall = false
    private var savedSpeaker: Boolean? = null
    private var sessionId = 0
    private var aec: AcousticEchoCanceler? = null
    private var aecReleaseFailed = false

    /** 本通是否真的改过全局通道；media 档全程 no-op，退出时也就不该复位。 */
    private var modeApplied = false

    /** 设置页改档：通话中立即生效；没通话只记下来，等下次开麦。 */
    fun update(next: AudioRoutePlan) {
        if (next == plan) return
        plan = next
        log("[通道] 档位=${plan.channel.key} AEC=${if (plan.forceAec) "开" else "关"}" +
            if (inCall) "（通话中，立即生效）" else "（下次开麦生效）", false)
        if (inCall) {
            applyMode()
            applyAec()
            val m = am
            log("[通道] 改档生效 实况 mode=${m?.let { modeName(it.mode) } ?: "?"}" +
                " 免提=${yn(m?.isSpeakerphoneOn == true)} AEC=${aecState()}", false)
        }
    }

    /** 开麦前调用：先切 mode，再建 AudioRecord（AEC 参考信号依赖 mode）。 */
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
        applyMode()
        log("[通道] 进入通话 档位=${plan.channel.key} mode=${modeName(m.mode)}" +
            " 免提=${yn(m.isSpeakerphoneOn)} AEC=" + when {
                !plan.channel.inCommunicationMode -> if (plan.forceAec) "跳过（媒体档）" else "关"
                plan.forceAec -> "待建"
                else -> "关"
            } +
            " | 结论: " + if (plan.channel.inCommunicationMode) "已按档位切通道" else "媒体档维持现状",
            false)
    }

    /** 采集已建好：force_aec 打开时按本路 session 建 AEC（失败只记日志，不阻断通话）。 */
    fun attachAec(id: Int) {
        sessionId = id
        if (!inCall) return
        if (id == 0) {
            if (plan.forceAec) log("[通道] AEC 未建：session=0（采集未就绪）", true)
            return
        }
        applyAec()
    }

    /** 停麦 / 挂断 / 断开：释放 AEC；本通改过通道才复位（media 档不允许碰系统全局状态）。 */
    fun exitCall() {
        if (!inCall) return
        inCall = false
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
        val m = am
        if (m == null) {
            log("[通道] 退出通话 跳过复位：AudioManager 不可用 session=$sid AEC=$aecText", true)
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
                return
            }
        }
        val head = if (needReset) "退出通话 复位 mode=" else "退出通话 当前 mode="
        log("[通道] $head${modeName(m.mode)} 免提=${yn(m.isSpeakerphoneOn)}" +
            " AEC=$aecText session=$sid" +
            " | 结论: " + if (needReset) "全局模式已还原" else "媒体档未改通道，无需复位",
            false)
    }

    /** 切 mode + 按档位决定是否强制免提；media 档且本通从未改过时完全不动系统。 */
    private fun applyMode() {
        val m = am ?: return
        val wantComm = plan.channel.inCommunicationMode
        if (!wantComm && !modeApplied) return
        try {
            m.mode = if (wantComm) AudioManager.MODE_IN_COMMUNICATION
            else AudioManager.MODE_NORMAL
            // mode 已改就记为「改过」：即使下面免提出异常，退出时也必须复位。
            modeApplied = wantComm
            m.isSpeakerphoneOn = if (plan.channel.forceSpeakerphone) true
            else (savedSpeaker ?: false)
        } catch (e: Exception) {
            log("[通道] 切 mode / 免提失败：${e.message}（缺 MODIFY_AUDIO_SETTINGS？）", true)
        }
    }

    private fun applyAec() {
        // 媒体档没有通话链路的回声参考信号：显式建了也是空转，所以不建；
        // 切到媒体档时顺手释放掉通话档建好的那个。
        if (!plan.channel.inCommunicationMode) {
            if (plan.forceAec && aec == null) log("[通道] AEC 跳过：媒体档无参考信号", false)
            releaseAec()
            return
        }
        if (!plan.forceAec) {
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
        plan.forceAec -> "未启用"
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
}
