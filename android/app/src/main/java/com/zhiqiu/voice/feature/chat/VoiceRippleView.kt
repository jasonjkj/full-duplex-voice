package com.zhiqiu.voice.feature.chat

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.LinearGradient
import android.graphics.Paint
import android.graphics.RadialGradient
import android.graphics.RectF
import android.graphics.Shader
import android.os.SystemClock
import android.util.AttributeSet
import android.view.View
import com.google.android.material.color.MaterialColors
import kotlin.math.max
import kotlin.math.min
import kotlin.math.pow

/**
 * 对话区顶部的「薄雾涟漪带」：知秋说话时从顶部向外扩散的浅色波纹。
 *
 * 红线（2026-11-02 与主人拍板）：
 *  - **必须画在消息层之下**（布局里排在 rvChat 之前），绝不做覆盖层 —— 压字就是失败；
 *  - **只在说话中出现**，聆听/思考时完全静止，避免整屏微动干扰阅读；
 *  - 透明度上限压得很低，靠「雾」的层次感，不靠亮度；
 *  - 只在存在感 > 0 时按 ~30fps 重绘，其余时刻一帧都不画（省电、不干扰列表滚动）。
 *
 * 性能做法：波纹环与中心柔光都在 [onSizeChanged] 里**预渲染成小位图**，动画只改
 * 缩放和 alpha，不在每帧新建 RadialGradient。
 */
class VoiceRippleView @JvmOverloads constructor(
    context: Context,
    attrs: AttributeSet? = null,
    defStyleAttr: Int = 0
) : View(context, attrs, defStyleAttr) {

    companion object {
        private const val FRAME_MS = 32L
        private const val RIPPLE_EVERY_MS = 680L
        private const val RIPPLE_LIFE_MS = 1500L
        private const val BMP = 128           // 预渲染位图边长（低分辨率，够用且便宜）
        private const val GLOW_SCALE_Y = 0.55f
        private const val RING_SCALE_Y = 0.45f
    }

    private val mistPaint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val glowPaint = Paint(Paint.FILTER_BITMAP_FLAG or Paint.ANTI_ALIAS_FLAG)
    private val ringPaint = Paint(Paint.FILTER_BITMAP_FLAG or Paint.ANTI_ALIAS_FLAG)

    private var glowBmp: Bitmap? = null
    private var ringBmp: Bitmap? = null
    private var builtTint = Color.TRANSPARENT

    /** 目标状态：通话中且知秋在说话。 */
    private var active = false
    /** 实际存在感 0..1：淡入 ~220ms、淡出 ~420ms，避免“啪”地出现/消失。 */
    private var presence = 0f
    private var level = 0f          // 0..1，来自播放 PCM 的 RMS
    private var smooth = 0f         // 平滑后的电平：攻击快、释放慢
    private var lastFrameAt = 0L
    private var lastRippleAt = 0L
    private val ripples = ArrayList<Long>(4)

    private val ticker = object : Runnable {
        override fun run() = frame()
    }

    init {
        importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
        glowPaint.isDither = true
        ringPaint.isDither = true
    }

    /** true = 说话中（开始扩散）；false = 淡出并停帧，画面随即归零。 */
    fun setActive(on: Boolean) {
        if (active == on) return
        active = on
        if (on && presence <= 0f) {
            val now = SystemClock.elapsedRealtime()
            lastFrameAt = now
            lastRippleAt = now
            smooth = 0f
            level = 0f
            ripples.clear()
            ripples.add(now)
        }
        removeCallbacks(ticker)
        post(ticker)
    }

    /** 播放电平 0..1（主线程调用）。 */
    fun setLevel(v: Float) {
        level = v.coerceIn(0f, 1f)
    }

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        buildArt(w, h)
    }

    private fun buildArt(w: Int, h: Int) {
        if (w <= 0 || h <= 0) return
        val tint = MaterialColors.getColor(this, com.google.android.material.R.attr.colorPrimary)
        // 顶部薄雾：顶部最深，向下淡出到 0
        mistPaint.shader = LinearGradient(
            0f, 0f, 0f, h * 0.95f,
            withAlpha(tint, 0.10f), Color.TRANSPARENT,
            Shader.TileMode.CLAMP
        )
        if (tint == builtTint && glowBmp != null && ringBmp != null) return
        builtTint = tint
        val c = BMP / 2f
        glowBmp = Bitmap.createBitmap(BMP, BMP, Bitmap.Config.ARGB_8888).also { bmp ->
            val cvs = Canvas(bmp)
            val paint = Paint(Paint.ANTI_ALIAS_FLAG)
            paint.shader = RadialGradient(
                c, c, c,
                intArrayOf(
                    withAlpha(tint, 0.42f),
                    withAlpha(tint, 0.16f),
                    withAlpha(tint, 0f)
                ),
                floatArrayOf(0f, 0.45f, 1f),
                Shader.TileMode.CLAMP
            )
            cvs.drawCircle(c, c, c, paint)
        }
        ringBmp = Bitmap.createBitmap(BMP, BMP, Bitmap.Config.ARGB_8888).also { bmp ->
            val cvs = Canvas(bmp)
            val paint = Paint(Paint.ANTI_ALIAS_FLAG)
            paint.shader = RadialGradient(
                c, c, c,
                intArrayOf(
                    withAlpha(tint, 0f),
                    withAlpha(tint, 0f),
                    withAlpha(tint, 0.34f),
                    withAlpha(tint, 0f)
                ),
                floatArrayOf(0f, 0.58f, 0.86f, 1f),
                Shader.TileMode.CLAMP
            )
            cvs.drawCircle(c, c, c, paint)
        }
    }

    override fun onDraw(canvas: Canvas) {
        if (presence <= 0f) return
        val w = width.toFloat()
        val h = height.toFloat()
        if (w <= 0f || h <= 0f) return

        val vis = presence
        mistPaint.alpha = (255 * vis).toInt().coerceIn(0, 255)
        canvas.drawRect(0f, 0f, w, h, mistPaint)

        val cx = w / 2f
        // 中心柔光：半径随电平放大/缩小，这一层承担「音量感」
        glowBmp?.let { bmp ->
            val r = h * 0.92f * (0.55f + smooth * 0.85f)
            val dst = RectF(cx - r, -r * GLOW_SCALE_Y, cx + r, r * GLOW_SCALE_Y)
            glowPaint.alpha = (255 * vis * (0.45f + smooth * 0.55f)).toInt().coerceIn(0, 255)
            canvas.drawBitmap(bmp, null, dst, glowPaint)
        }

        // 涟漪：从顶部中心向外扩散，越往外越淡
        ringBmp?.let { bmp ->
            val now = SystemClock.elapsedRealtime()
            val maxR = w * 0.62f
            for (start in ripples) {
                val p = (now - start).toFloat() / RIPPLE_LIFE_MS
                if (p <= 0f || p >= 1f) continue
                val r = maxR * p
                val dst = RectF(cx - r, -r * RING_SCALE_Y, cx + r, r * RING_SCALE_Y)
                val fade = (1f - p).pow(1.6f)
                ringPaint.alpha = (255 * vis * fade * (0.35f + smooth * 0.65f))
                    .toInt().coerceIn(0, 255)
                canvas.drawBitmap(bmp, null, dst, ringPaint)
            }
        }
    }

    private fun frame() {
        val now = SystemClock.elapsedRealtime()
        val dt = (now - lastFrameAt).coerceAtLeast(1L).toFloat()
        lastFrameAt = now

        // 存在感：出现快、退场慢，避免和句子边界打架
        presence = if (active) min(1f, presence + dt / 220f)
        else max(0f, presence - dt / 420f)
        if (presence <= 0f) {
            smooth = 0f
            level = 0f
            ripples.clear()
            invalidate()
            return              // 彻底停下，不再排帧
        }

        // 攻击快（~80ms）、释放慢（~300ms），和听感一致，不随音节乱跳
        val rate = if (level > smooth) dt / 80f else dt / 300f
        smooth += (level - smooth) * min(1f, rate)

        if (active && now - lastRippleAt >= RIPPLE_EVERY_MS) {
            lastRippleAt = now
            ripples.add(now)
        }
        ripples.removeAll { now - it >= RIPPLE_LIFE_MS }

        invalidate()
        postDelayed(ticker, FRAME_MS)
    }

    override fun onDetachedFromWindow() {
        removeCallbacks(ticker)
        super.onDetachedFromWindow()
    }

    private fun withAlpha(color: Int, a: Float): Int = Color.argb(
        (255 * a).toInt().coerceIn(0, 255),
        Color.red(color), Color.green(color), Color.blue(color)
    )
}
