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
     * 通话中红实心圆；建链中整颗收起。
     */
    fun setCircle(visible: Boolean, active: Boolean)
    fun showProgress(show: Boolean)
    fun showGlyph(show: Boolean)
}

/** 把三态外观落到控件上：这里少写一行，`CallKeyApplyTest` 就会红。 */
fun applyCallKey(v: CallKeyVisual, t: CallKeyTarget) {
    t.setEnabled(v.enabled)
    t.setLabel(v.contentDescriptionRes)
    t.setGlyph(
        glyphRes = if (v.state == CallKeyState.IN_CALL) R.drawable.ic_call_hangup_32 else R.drawable.ic_call,
        tintError = v.state == CallKeyState.IN_CALL,
    )
    t.setCircle(visible = v.state != CallKeyState.CONNECTING, active = v.state == CallKeyState.IN_CALL)
    t.showProgress(v.state == CallKeyState.CONNECTING)
    t.showGlyph(v.state != CallKeyState.CONNECTING)
}
