package com.zhiqiu.voice.shared.status

import com.zhiqiu.voice.R

/**
 * 通话键「模型 → 视图」的唯一落点。
 *
 * 为什么抽最小能力面：本项目没有 Robolectric，直接在 MainActivity 里对 View 赋值
 * 是 JVM 测不到的 —— 字段声明了却漏读（`enabled` 就这么死过一次），单测照样全绿，
 * 只有真机才发现「按钮该灰没灰 / 该能不能点都不对」。
 * 抽成接口后，模型里每个字段是否真的驱动了控件，都能用 fake 逐项断言。
 */
interface CallKeyTarget {
    fun setEnabled(enabled: Boolean)
    fun setLabel(resId: Int)
    fun setGlyph(glyphRes: Int, tintError: Boolean)

    /**
     * 圈底：两态同径 24dp，只换画法 —— 未通话细描边圆圈（线条语言对齐「新建对话」⊕），
     * 通话中/暂停中一律红实心圆（暂停也是一通没挂的电话，必须一眼看出能挂断）；建链中整颗收起。
     */
    fun setCircle(visible: Boolean, active: Boolean)
    fun showProgress(show: Boolean)
    fun showGlyph(show: Boolean)
}

/** 把四态外观落到控件上：这里少写一行，`CallKeyApplyTest` 就会红。 */
fun applyCallKey(v: CallKeyVisual, t: CallKeyTarget) {
    t.setEnabled(v.enabled)
    t.setLabel(v.contentDescriptionRes)
    // 通话中与暂停中都是「挂断」入口（暂停也是一通没挂的电话）：一律红实心。
    // 暂停若画成描边听筒，切到会话/日志页时会像「未接通」，用户不敢点（2026-12-02 现场反馈）；
    // 「已让出麦克风」由状态条文案说明，不必靠按钮变灰表达。
    val hangup = v.state == CallKeyState.IN_CALL || v.state == CallKeyState.SUSPENDED
    t.setGlyph(
        glyphRes = if (hangup) R.drawable.ic_call_hangup_32 else R.drawable.ic_call,
        tintError = hangup,
    )
    t.setCircle(visible = v.state != CallKeyState.CONNECTING, active = hangup)
    t.showProgress(v.state == CallKeyState.CONNECTING)
    t.showGlyph(v.state != CallKeyState.CONNECTING)
}
