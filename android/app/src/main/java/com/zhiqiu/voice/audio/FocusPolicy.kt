package com.zhiqiu.voice.audio

import android.media.AudioManager

/**
 * 音频焦点变化的处置判定（2026-11-08，D11）。
 *
 * 铁律：**判不准的事只能触发「暂停」，不能触发「挂断」** —— 暂停能回来，挂断要用户重拨。
 *
 * | 焦点信号 | 处置 |
 * |---|---|
 * | `CAN_DUCK`（导航/通知压音量） | 只把播放音量降到 50%，不停麦、不暂停 |
 * | `LOSS_TRANSIENT` / `LOSS` | 暂停通话（可恢复），不挂断 |
 * | `GAIN` | 恢复音量并解除暂停 |
 */
enum class FocusAction { DUCK, PAUSE, RESUME, IGNORE }

object FocusPolicy {
    fun forChange(change: Int): FocusAction = when (change) {
        AudioManager.AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK -> FocusAction.DUCK
        AudioManager.AUDIOFOCUS_LOSS_TRANSIENT, AudioManager.AUDIOFOCUS_LOSS -> FocusAction.PAUSE
        AudioManager.AUDIOFOCUS_GAIN -> FocusAction.RESUME
        else -> FocusAction.IGNORE
    }

    /** 被压低时的播放音量系数（只压低，不接受别的处置）。 */
    const val DUCK_VOLUME = 0.5f
}
