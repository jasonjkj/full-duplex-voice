package com.zhiqiu.voice.audio

import android.content.Context
import android.media.AudioManager
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.AutomaticGainControl
import android.media.audiofx.NoiseSuppressor
import android.os.Build
import com.zhiqiu.voice.shared.diagnostics.VoiceLog

/**
 * 采集自检探针：把「这台机器到底有没有 AEC / 是不是降级成裸 MIC」钉进日志页
 * （二期-1 前半，只打日志，不改音频通道）。
 *
 * 只在主进程 `onCreate` 里 [attach] 一次；采集启动成功后由 [MicCapture] 调 [logSelfCheck]。
 */
object AudioProbe {

    @Volatile
    private var am: AudioManager? = null

    fun attach(context: Context) {
        am = context.applicationContext.getSystemService(Context.AUDIO_SERVICE) as? AudioManager
    }

    /** 采集真的开起来之后调一次：失败路径不写，免得日志里出现「没开麦也有自检」。 */
    fun logSelfCheck(usedSource: Int, degrade: String? = null) {
        val manager = am ?: return
        VoiceLog.log(
            AudioSelfCheck(
                model = Build.MODEL ?: "?",
                sdk = Build.VERSION.SDK_INT,
                source = sourceName(usedSource),
                aec = AcousticEchoCanceler.isAvailable(),
                ns = NoiseSuppressor.isAvailable(),
                agc = AutomaticGainControl.isAvailable(),
                mode = modeName(manager.mode),
                speaker = manager.isSpeakerphoneOn,
                degrade = degrade
            ).line()
        )
    }

    private fun sourceName(src: Int): String = when (src) {
        MediaRecorder.AudioSource.VOICE_COMMUNICATION -> "VOICE_COMMUNICATION"
        MediaRecorder.AudioSource.MIC -> "MIC"
        MediaRecorder.AudioSource.VOICE_RECOGNITION -> "VOICE_RECOGNITION"
        MediaRecorder.AudioSource.DEFAULT -> "DEFAULT"
        else -> "src$src"
    }

    private fun modeName(mode: Int): String = when (mode) {
        AudioManager.MODE_NORMAL -> "NORMAL"
        AudioManager.MODE_IN_COMMUNICATION -> "IN_COMMUNICATION"
        AudioManager.MODE_IN_CALL -> "IN_CALL"
        AudioManager.MODE_RINGTONE -> "RINGTONE"
        else -> "mode$mode"
    }
}
