package com.zhiqiu.voice.feature.chat

/** 气泡附带的标记：草稿（边说边出、还没定稿） / 被打断。 */
enum class BubbleBadge { NONE, DRAFT, INTERRUPTED }

/** 渲染参数：badge 决定角标，dim 决定气泡淡化程度。 */
data class BubbleLook(val badge: BubbleBadge, val dim: Float)

/** 淡化下限：低于 0.6 正文在深色主题下会糊。 */
private const val DIM_MARKED = 0.72f

/**
 * 展示层判定（纯函数，可 JVM 测）。
 *
 * 草稿优先于打断：草稿说的是「这句还没定稿、还会变」，比「被打断」更要紧，
 * 两者同时成立时只显示草稿。
 */
fun bubbleLook(isPartial: Boolean, isInterrupted: Boolean): BubbleLook = when {
    isPartial -> BubbleLook(BubbleBadge.DRAFT, DIM_MARKED)
    isInterrupted -> BubbleLook(BubbleBadge.INTERRUPTED, DIM_MARKED)
    else -> BubbleLook(BubbleBadge.NONE, 1.0f)
}
