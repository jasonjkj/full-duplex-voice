package com.zhiqiu.voice.audio

import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import com.zhiqiu.voice.protocol.Wire
import kotlin.concurrent.thread
import kotlin.math.max

/**
 * 上行采集：`AudioRecord` 16k / 单声道 / PCM16LE，攒够 20ms（320 采样 / 640B）回调一帧。
 *
 * 源用 `VOICE_COMMUNICATION`（不是 `MIC`）：这是**带 AEC 的那个源**——
 * 它会把正在播放的下行音频当作参考信号喂给回声消除器，
 * 否则外放场景下 AI 自己的声音会绕回上行被服务端 VAD 判成「主人插话」自打断。
 * 代价：个别设备会做窄带处理；不支持时降级 `MIC` 并上报。
 *
 * 回调里同时给出本帧 RMS（0..1），供本地打断判定与 UI 电平条共用（同一算法）。
 */
class MicCapture(
    private val onFrame: (ByteArray, Float) -> Unit,
    private val onError: (String) -> Unit,
    private val sampleRate: Int = Wire.TARGET_RATE,
    private val frameSamples: Int = Wire.FRAME_SAMPLES
) {
    private val frameBytes = frameSamples * 2   // PCM16 每采样 2 字节

    @Volatile
    private var running = false
    private var recorder: AudioRecord? = null
    private var thread: Thread? = null

    /** 当前实际使用的音频源（降级时可从这里读到） */
    var usedSource: Int = MediaRecorder.AudioSource.VOICE_COMMUNICATION
        private set

    /** 本路采集的音频会话 id（AEC 绑定用；未启动时为 0）。 */
    val audioSessionId: Int get() = recorder?.audioSessionId ?: 0

    /** 降级原因（只给自检日志用）：正常用通话源时为 null。 */
    private var degradeReason: String? = null

    val isRunning: Boolean get() = running

    fun start(): Boolean {
        if (running) return true
        val minBuf = AudioRecord.getMinBufferSize(
            sampleRate, AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT
        )
        if (minBuf <= 0) {
            onError("AudioRecord 不支持 16k/mono/16bit（getMinBufferSize=$minBuf）")
            return false
        }
        // 缓冲取「设备最小值」与 80ms 的较大者。
        // 实测踩坑：早先是 frameBytes*10 = 200ms，光这一层就给上行加了 200ms 迟滞
        // （用户说完 → 服务端才收到最后一帧 → 再走 VAD 判停/ASR），
        // 叠加下行就是肉眼的「比网页慢」。80ms 仍留足 4 帧抗抖动，不牺牲稳定性。
        val rec = createRecorder(max(minBuf, frameBytes * 4))
            ?: run {
                onError("AudioRecord 创建失败：麦克风可能被占用或权限未授予")
                return false
            }
        recorder = rec
        running = true
        return try {
            rec.startRecording()
            thread = thread(name = "zq-mic", priority = Thread.NORM_PRIORITY + 1) { pump(rec) }
            // 二期-1 前半：采集真的开起来之后打一条自检（源 / AEC / 音频模式 / 外放）。
            // 只落日志页，不切通道、不改任何行为。
            AudioProbe.logSelfCheck(usedSource, degradeReason)
            true
        } catch (e: SecurityException) {
            running = false
            rec.release()
            recorder = null
            onError("录音被拒绝（权限？）：${e.message}")
            false
        } catch (e: Exception) {
            running = false
            rec.release()
            recorder = null
            onError("录音启动失败：${e.message}")
            false
        }
    }

    private fun createRecorder(bufSize: Int): AudioRecord? {
        fun trySource(src: Int): AudioRecord? = try {
            val r = AudioRecord(
                src, sampleRate,
                AudioFormat.CHANNEL_IN_MONO, AudioFormat.ENCODING_PCM_16BIT, bufSize
            )
            if (r.state == AudioRecord.STATE_INITIALIZED) {
                usedSource = src
                r
            } else {
                r.release()
                null
            }
        } catch (e: IllegalArgumentException) {
            null
        } catch (e: SecurityException) {
            // 权限在运行中被撤销时构造器会直接抛 SecurityException（本类拿不到 Context
            // 做运行期自查，所以在这里按「显式处理」而不是 suppress 掉 lint）。
            // 上层据此走 onError，不让进程崩。
            null
        }
        // 首选带 AEC 的通话源；不可用退回裸 MIC（无 AEC，只能靠服务端 barge_guard 兜底）
        val preferred = trySource(MediaRecorder.AudioSource.VOICE_COMMUNICATION)
        if (preferred != null) return preferred
        degradeReason = "VOICE_COMMUNICATION 不可用"
        return trySource(MediaRecorder.AudioSource.MIC)
    }

    private fun pump(rec: AudioRecord) {
        val buf = ByteArray(frameBytes)
        val framer = MicFramer(frameBytes)
        while (running) {
            val n = try {
                rec.read(buf, 0, frameBytes)
            } catch (e: Exception) {
                if (running) onError("读麦克风失败：${e.message}")
                break
            }
            when {
                n <= 0 -> {                     // ERROR_* 或异常：让出 CPU，等 running 变 false
                    if (running) {
                        try {
                            Thread.sleep(10)
                        } catch (_: InterruptedException) {
                            break
                        }
                    }
                }
                // 短读也要收：攒够一帧才发，残尾停采时补零成帧（旧实现直接丢，等于挖洞）
                else -> for (frame in framer.push(buf, n)) {
                    onFrame(frame, Wire.rmsOf(frame))
                }
            }
        }
        framer.drain()?.let { onFrame(it, Wire.rmsOf(it)) }
    }

    fun stop() {
        running = false
        thread?.join(300)
        thread = null
        recorder?.let {
            try {
                if (it.recordingState == AudioRecord.RECORDSTATE_RECORDING) it.stop()
            } catch (_: Exception) {
            }
            try {
                it.release()
            } catch (_: Exception) {
            }
        }
        recorder = null
    }
}
