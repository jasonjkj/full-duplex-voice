package com.zhiqiu.voice.domain.overrides

/**
 * 单选组的唯一状态源：任意时刻至多一个选项处于选中态。
 *
 * 现在的显示层是**真下拉框**（不是一组单选控件），但「选中态只有一份」这条规则不变：
 * 下拉只从 [selected] 派生当前值，不另存一份 —— 否则展开项与显示值会各说各话。
 */
class SingleChoice(
    options: List<String>,
    /** 本地已选值（可能是旧值 / 服务端已下架的值）。 */
    current: String = "",
    /** 服务端默认项。**不保证在 options 里**：`_slot()` 只在它在选项里时才提到第一位。 */
    default: String = "",
) {
    private val opts: List<String> = options.toList()

    /**
     * 初值裁决：本地已选（合法）→ 服务端默认项（**必须真在 options 里**）→ 第一项。
     *
     * 不能假设「服务端默认项 = options[0]」：`gateway/core/wiring.py` 的 `_slot()`
     * 只在默认项已在选项里时才把它挪到第一位，`default="fake", options=["fake2"]`
     * 是合法下发。此时默认项不可用，只能回落到当前生效值（即第一项）。
     */
    var selected: String = when {
        current.isNotBlank() && opts.contains(current) -> current
        default.isNotBlank() && opts.contains(default) -> default
        else -> opts.firstOrNull().orEmpty()
    }
        private set

    fun isSelected(option: String): Boolean = option == selected

    /** 选中一个合法选项；返回是否真的变了（非法值、重复值一律忽略）。 */
    fun select(option: String): Boolean {
        if (option == selected || !opts.contains(option)) return false
        selected = option
        return true
    }

    /** 当前选中项在整组中的个数（恒为 0 或 1，空列表为 0）。 */
    fun selectedCount(): Int = if (opts.contains(selected)) 1 else 0
}
