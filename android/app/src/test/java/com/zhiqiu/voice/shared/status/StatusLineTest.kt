package com.zhiqiu.voice.shared.status

import com.zhiqiu.voice.R

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * 外壳状态条文本选择钉现状（R10 抽取前先写）。
 *
 * 现状要点：有固定文案就显示固定文案（带参数优先带参数）；没有固定文案但处于轮次态
 * 就交给对话页的轮次文案（思考秒表/打断提示）；两者都没有 → 什么都不做（连读屏播报也不发）。
 * 两者同时存在时固定文案优先（归约器本应互斥，这里钉住优先级）。
 */
class StatusLineTest {

    private fun status(res: Int, arg: Int? = null) = UiCommand.Status(res, arg)

    @Test
    fun `固定文案带参数时输出参数化文案`() {
        assertEquals(
            StatusLine.ArgText(R.string.conn_retry, 3),
            statusLine(status(R.string.conn_retry, 3), isTurn = false),
        )
    }

    @Test
    fun `固定文案不带参数时原样输出`() {
        assertEquals(
            StatusLine.Text(R.string.conn_off),
            statusLine(status(R.string.conn_off), isTurn = false),
        )
    }

    @Test
    fun `没有固定文案但处于轮次态时交给轮次文案`() {
        assertEquals(StatusLine.Turn, statusLine(null, isTurn = true))
    }

    @Test
    fun `两者都没有就什么都不做`() {
        assertEquals(StatusLine.None, statusLine(null, isTurn = false))
    }

    @Test
    fun `固定文案优先于轮次态`() {
        assertEquals(
            StatusLine.Text(R.string.conn_off),
            statusLine(status(R.string.conn_off), isTurn = true),
        )
    }
}
