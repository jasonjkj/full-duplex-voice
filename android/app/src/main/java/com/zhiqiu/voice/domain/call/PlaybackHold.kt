package com.zhiqiu.voice.domain.call

/**
 * 误打断续播的保留窗口（纯逻辑，零 Android 依赖）。
 *
 * 服务端在「按声音判定」的打断里给 `interrupt.retain_ms > 0`：客户端暂停播放但保留队列，
 * 等 `response.audio.resume` 接着播。窗口在三种情况下收口：
 * 1. resume 到达 → 正常续播；
 * 2. 新世代音频到达 → 丢弃保留队列（硬约束：防两代声音叠在一起）；
 * 3. 定时器到期 → 丢弃保留队列。
 *
 * 判定归域、渲染留宿主：本类只说「现在该不该保留」，`PcmPlayer` 只做 hold/dropHeld。
 */
class PlaybackHold {

    /** 当前保留窗口的毫秒数；0 = 未保留。 */
    var retainMs: Long = 0L
        private set

    val active: Boolean get() = retainMs > 0

    /** 收到 interrupt：`retainMs > 0` 起窗，否则视为普通打断（丢弃队列）。返回是否保留。 */
    fun onInterrupt(retainMs: Int): Boolean {
        this.retainMs = if (retainMs > 0) retainMs.toLong() else 0L
        return active
    }

    /** 收到 resume：窗口收口（由宿主恢复播放）。返回此前是否在保留。 */
    fun onResume(): Boolean = clear()

    /** 新世代音频到达：窗口收口（由宿主丢弃保留队列）。返回此前是否在保留。 */
    fun onNewAudio(): Boolean = clear()

    /** 保留定时器到期：窗口收口（由宿主丢弃保留队列）。返回此前是否在保留。 */
    fun onTimeout(): Boolean = clear()

    private fun clear(): Boolean {
        val was = active
        retainMs = 0L
        return was
    }
}
