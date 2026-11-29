package com.zhiqiu.voice.shared.status

import com.zhiqiu.voice.R
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class DisconnectReasonTest {

    @Test
    fun `鉴权关闭码归鉴权失败`() {
        assertEquals(DisconnectReason.AUTH, reasonFromClose(4401))
        assertEquals(DisconnectReason.AUTH, reasonFromClose(4403))
    }

    @Test
    fun `异常断链归网络`() {
        assertEquals(DisconnectReason.NETWORK, reasonFromClose(1006))
        assertEquals(DisconnectReason.NETWORK, reasonFromClose(1005))
    }

    @Test
    fun `服务端内部错误归不可达`() {
        assertEquals(DisconnectReason.SERVER_UNREACHABLE, reasonFromClose(1011))
        assertEquals(DisconnectReason.SERVER_UNREACHABLE, reasonFromClose(1013))
    }

    @Test
    fun `正常关闭不算故障原因`() {
        assertNull(reasonFromClose(1000))
    }

    @Test
    fun `连接被拒或超时归服务端不可达`() {
        assertEquals(DisconnectReason.SERVER_UNREACHABLE, reasonFromFailure("Connection refused"))
        assertEquals(DisconnectReason.SERVER_UNREACHABLE, reasonFromFailure("connect timed out"))
    }

    @Test
    fun `本地网络中断归网络`() {
        assertEquals(DisconnectReason.NETWORK, reasonFromFailure("Software caused connection abort"))
        assertEquals(DisconnectReason.NETWORK, reasonFromFailure(null))
    }

    @Test
    fun `每种原因各有文案`() {
        assertEquals(R.string.conn_reason_network, reasonTextRes(DisconnectReason.NETWORK))
        assertEquals(R.string.conn_reason_server, reasonTextRes(DisconnectReason.SERVER_UNREACHABLE))
        assertEquals(R.string.conn_reason_auth, reasonTextRes(DisconnectReason.AUTH))
        assertEquals(R.string.conn_reason_exhausted, reasonTextRes(DisconnectReason.RETRY_EXHAUSTED))
    }
}
