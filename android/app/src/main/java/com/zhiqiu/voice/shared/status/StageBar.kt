package com.zhiqiu.voice.shared.status

import com.zhiqiu.voice.R

/** 一轮对话的三段：听到 → 在想 → 在说。 */
enum class TurnStage { HEARD, THINKING, SPEAKING }

/** 分段视图模型：`active == null` = 不在轮次中，整条分段隐藏。 */
data class StageBarState(val active: TurnStage?, val seconds: Long? = null)

/** 某段停留多久才显示「明确的等待指示」。 */
const val WAIT_HINT_MS = 2_000L

/** 服务端轮次态 → 阶段。认不出（idle/空/未知）一律 null：不猜、不默认高亮。 */
fun stageOf(state: String): TurnStage? = when (state) {
    "listening", "transcribing" -> TurnStage.HEARD
    "thinking" -> TurnStage.THINKING
    "speaking" -> TurnStage.SPEAKING
    else -> null
}

/** 段内停留 ≥ [WAIT_HINT_MS] 才带秒数（向下取整）。 */
fun stageBar(state: String, elapsedMs: Long): StageBarState {
    val stage = stageOf(state) ?: return StageBarState(null)
    val seconds = if (elapsedMs >= WAIT_HINT_MS) elapsedMs / 1000L else null
    return StageBarState(stage, seconds)
}

fun stageLabelRes(stage: TurnStage): Int = when (stage) {
    TurnStage.HEARD -> R.string.stage_heard
    TurnStage.THINKING -> R.string.stage_thinking
    TurnStage.SPEAKING -> R.string.stage_speaking
}
