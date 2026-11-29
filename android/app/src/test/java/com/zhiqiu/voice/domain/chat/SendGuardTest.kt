package com.zhiqiu.voice.domain.chat

import org.junit.Assert.assertEquals
import org.junit.Test

/**
 * 发送前置判定：把 `sendTyped` 里「空文本静默丢弃 / 未连接或没引擎提示 / 放行」
 * 以及 `sendImage` 的「在线/离线提示档位」钉成现状。
 *
 * 顺序也是现状的一部分：先判空（空文本**不提示**，哪怕离线），再判连接。
 * 判定只出语义（[SendRejectReason]/[ImageLocalHint]），文案由表现层映射。
 */
class SendGuardTest {

    @Test
    fun `空文本静默丢弃，不发也不提示`() {
        assertEquals(SendDecision.Ignore, sendGuard("", connected = true, hasEngine = true))
    }

    @Test
    fun `纯空白按空文本处理（trim 后为空）`() {
        assertEquals(SendDecision.Ignore, sendGuard("   \n\t ", connected = true, hasEngine = true))
    }

    @Test
    fun `空文本优先于连接判定，离线也不弹提示`() {
        assertEquals(SendDecision.Ignore, sendGuard("", connected = false, hasEngine = false))
    }

    @Test
    fun `未连接时拒绝，原因是需要连接`() {
        assertEquals(
            SendDecision.Reject(SendRejectReason.NEED_CONNECTION),
            sendGuard("你好", connected = false, hasEngine = true),
        )
    }

    @Test
    fun `有连接但没有引擎同样拒绝，不发`() {
        assertEquals(
            SendDecision.Reject(SendRejectReason.NEED_CONNECTION),
            sendGuard("你好", connected = true, hasEngine = false),
        )
    }

    @Test
    fun `在线且有引擎就放行，文本已 trim`() {
        assertEquals(SendDecision.Send("你好"), sendGuard("  你好  ", connected = true, hasEngine = true))
    }
}
