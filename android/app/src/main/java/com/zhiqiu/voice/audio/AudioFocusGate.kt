package com.zhiqiu.voice.audio

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioManager
import android.os.Build
import android.os.Handler
import android.os.Looper

/**
 * 音频焦点闸：来电话、微信语音、音乐播放器起播时，系统会发焦点变化，
 * 客户端必须**让路** —— 否则两边抢喇叭，用户听到的是混音 + AI 还在自言自语。
 *
 * 行为契约（2026-11-08 改，D11）：
 *  - 拿到焦点 → 正常收音/出声；
 *  - `CAN_DUCK`（导航/通知压音量）→ **只降播放音量**，不停麦、不暂停；
 *  - 临时/永久丢失 → 一律 `onLost`，由上层**暂停**（可恢复）；**永不挂断**；
 *  - 焦点回来 → 音量复原 + 上层按需恢复（「按需」= 只恢复丢焦点之前的开关状态）。
 */
class AudioFocusGate(
    context: Context,
    private val onLost: (transient: Boolean) -> Unit,
    private val onGain: () -> Unit,
    private val onDuck: (ducked: Boolean) -> Unit = {}
) {

    private val am = context.getSystemService(Context.AUDIO_SERVICE) as AudioManager

    private val attrs = AudioAttributes.Builder()
        // 2026-11-02：**不能用 USAGE_VOICE_COMMUNICATION** —— 声明成「通话」会让系统进入通话
        // 音频模式，国产 ROM 上常见表现就是「开着本 App，其它 App 的媒体/语音整体没声」。
        // 本 App 的回放本来就走媒体通道（PcmPlayer 是 USAGE_MEDIA），焦点声明必须同口径。
        //
        // 2026-11-08 例外：主人拍板要走「通话通道 + 强制免提 + 显式 AEC」，与上面这条**正面冲突**。
        // 但旧实测的前提是「没有强制免提」，谁对只能真机重测，所以口径先不改 —— 现状是
        // 媒体通道 + VOICE_COMMUNICATION 采集源（能白拿系统 AEC 就不切通道）。
        // 拍板与两步走见 docs/plans/2026-11-08-二期任务-候选清单.md 二期-1。
        .setUsage(AudioAttributes.USAGE_MEDIA)
        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
        .build()

    /** 缓存**同一个** request 对象：官方要求 abandon 传回 request 时的那一个。 */
    private var req: android.media.AudioFocusRequest? = null

    @Volatile
    var granted = false
        private set

    /** 当前是否处于「被压低」状态：重新拿到焦点时必须复原，否则整通对话永久半音量。 */
    @Volatile
    private var ducked = false

    private val listener = AudioManager.OnAudioFocusChangeListener { change ->
        when (FocusPolicy.forChange(change)) {
            FocusAction.RESUME -> {
                granted = true
                ducked = false
                onDuck(false)
                onGain()
            }
            FocusAction.PAUSE -> {
                granted = false
                onLost(change == AudioManager.AUDIOFOCUS_LOSS_TRANSIENT)
            }
            // 压低音量（导航/通知）：只把播放音量降下来，**不**停麦、**不**暂停通话。
            // 旧实现把它当「让路」直接暂停整通电话，一个提示音就能打断对话（条目 6）。
            FocusAction.DUCK -> {
                ducked = true
                onDuck(true)
            }
            FocusAction.IGNORE -> Unit
        }
    }

    fun request(): Boolean {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return true
        if (granted) return true          // 已持有就别重复请求（重复请求会不断重置别的 App）
        // **TRANSIENT**，不是 TRANSIENT_EXCLUSIVE（2026-11-02 改）：
        // 独占焦点会把其它 App 的音频「按住不放」，用户体感就是「开着本 App，别的
        // App 语音全不能用」。TRANSIENT 下别的 App 随时能抢走焦点，我们收到
        // LOSS_TRANSIENT 就让路（见 listener），两边互不阻塞。
        val r = req ?: android.media.AudioFocusRequest.Builder(
            AudioManager.AUDIOFOCUS_GAIN_TRANSIENT
        )
            .setAudioAttributes(attrs)
            .setOnAudioFocusChangeListener(listener, Handler(Looper.getMainLooper()))
            .build()
            .also { req = it }
        granted = am.requestAudioFocus(r) == AudioManager.AUDIOFOCUS_REQUEST_GRANTED
        if (granted && ducked) {
            // 重新拿到焦点 = 让路结束：把「压低」复原。少了这一步，duck → LOSS → 重试
            // 成功（或用户手动点麦）之后整通对话都是半音量（第二轮评审 Important）。
            ducked = false
            onDuck(false)
        }
        return granted
    }

    fun abandon() {
        granted = false
        ducked = false
        onDuck(false)                     // 释放焦点即复原音量，别让「压低」状态残留
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return
        // 没请求过就什么都不做：早先每次 new 一个新对象来 abandon，和请求时那个
        // 不是同一个实例，释放不一定生效 —— 焦点被长期占住也是「别的 App 没声」的来源。
        val r = req ?: return
        req = null
        am.abandonAudioFocusRequest(r)
    }
}
