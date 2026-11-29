package com.zhiqiu.voice.shared.status

import com.zhiqiu.voice.R
import com.zhiqiu.voice.shared.diagnostics.TurnMeter

/**
 * 状态文案与诊断行组合（纯 Kotlin，无 Android 依赖；只引用资源 id 常量，JVM 可测）。
 *
 * 为什么单独抽：`chatTurnLabel` / `brainShortLabel` / 诊断行原本三层 if 与 getString 混排，
 * 「思考才拼秒表」「关键词档位才提示打断」「没快照不显示上一轮数字」这些边界读代码才能确认。
 */
enum class TurnLabelKind {
    /** 说话中 · 关键词打断档位：提示可以喊「打断」。 */
    SPEAKING_HINT,

    /** 落到状态表（聆听/待机/能量档位的说话中）。 */
    STATE,

    /** 思考中：拼秒表与当前大脑档位。 */
    THINKING,
}

/** 文案分支选择：[v] 为服务端轮次态，[bargeKeyword] 为打断档位是否关键词。 */
fun turnLabelKind(v: String, bargeKeyword: Boolean): TurnLabelKind = when {
    v == "speaking" && bargeKeyword -> TurnLabelKind.SPEAKING_HINT
    v == "thinking" -> TurnLabelKind.THINKING
    else -> TurnLabelKind.STATE
}

/** 大脑简称：只认两档，认不出回 0（调用方显示原始配置名）。 */
fun brainShortRes(key: String): Int = when (key) {
    "ark" -> R.string.state_brain_ark
    "gateway" -> R.string.state_brain_gateway
    else -> 0
}

/** 诊断耗时行：有本轮快照就显示分解，否则回落状态文案（绝不显示上一轮的数字）。 */
fun diagTimingText(report: TurnMeter.Report?, stateFallback: String): String =
    report?.text() ?: stateFallback
