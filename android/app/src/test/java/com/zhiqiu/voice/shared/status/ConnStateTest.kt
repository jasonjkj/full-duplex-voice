package com.zhiqiu.voice.shared.status

import com.zhiqiu.voice.R

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * 连接状态机测试。
 * 场景：建链/重连/ready 各阶段的状态迁移。
 * 断言：相位与重试次数唯一真源，状态条映射不出现第二套判断。
 * 禁止的通过方式：不得在 Activity 里另起布尔量（connected/connecting）各自判断。
 */
class ConnStateTest {

    @Test
    fun `默认是离线`() {
        val s = ConnState()
        assertEquals(ConnPhase.OFFLINE, s.phase)
        assertFalse(s.online)
        assertEquals(ConnStatusKind.OFFLINE, connStatusKind(s, micOn = true, busyOwner = "none"))
    }

    @Test
    fun `发起建链进入连接中`() {
        val s = ConnState().connecting()
        assertEquals(ConnPhase.CONNECTING, s.phase)
        assertFalse(s.online)
        assertEquals(ConnStatusKind.CONNECTING, connStatusKind(s, micOn = false, busyOwner = "none"))
    }

    @Test
    fun `重连等待显示第N次`() {
        val s = ConnState().connecting(3)
        assertEquals(3, s.attempt)
        assertTrue(s.retrying)
        assertEquals(ConnStatusKind.RETRYING, connStatusKind(s, micOn = true, busyOwner = "none"))
    }

    @Test
    fun `ready成功后在线并清零重试次数`() {
        val s = ConnState().connecting(4).connected(true)
        assertTrue(s.online)
        assertEquals(0, s.attempt)
        assertEquals(ConnStatusKind.IDLE, connStatusKind(s, micOn = false, busyOwner = "none"))
        assertEquals(ConnStatusKind.TURN, connStatusKind(s, micOn = true, busyOwner = "none"))
    }

    @Test
    fun `断链回到离线且状态条不冒充通话`() {
        val s = ConnState().connected(true).connected(false)
        assertEquals(ConnPhase.OFFLINE, s.phase)
        assertFalse(s.online)
        assertEquals(ConnStatusKind.OFFLINE, connStatusKind(s, micOn = true, busyOwner = "self"))
    }

    @Test
    fun `麦克风被占用时报暂停而不是轮次`() {
        val s = ConnState().connected(true)
        assertEquals(
            ConnStatusKind.PAUSED,
            connStatusKind(s, micOn = true, busyOwner = "other"),
        )
    }

    /**
     * 回归防：Activity 重建从快照恢复时，micWanted=true 但连接仍离线，
     * 不得把界面渲染成「通话中」（旧实现从 OFFLINE 起且不看 mic，会双向撒谎）。
     */
    @Test
    fun `快照离线不得冒充通话中`() {
        val restored = ConnState()
        assertEquals(
            ConnStatusKind.OFFLINE,
            connStatusKind(restored, micOn = true, busyOwner = "none"),
        )
    }

    @Test
    fun `快照在线且mic开关一致时才报通话`() {
        assertEquals(
            ConnStatusKind.TURN,
            connStatusKind(ConnState().connected(true), micOn = true, busyOwner = "self"),
        )
        assertEquals(
            ConnStatusKind.IDLE,
            connStatusKind(ConnState().connected(true), micOn = false, busyOwner = "none"),
        )
    }

    @Test
    fun `连接中也能停止重连`() {
        assertFalse(ConnState().canStop)
        assertTrue(ConnState().connecting(5).canStop)
        assertTrue(ConnState().connected(true).canStop)
    }

    /**
     * 回归防（2026-11-04 通知栏「已闭麦」vs 主界面「待机」）：
     * 在线但用户没开通话，无论前台后台都只能是「待机」——
     * 旧实现把「界面不让占麦」直接报成「已闭麦/已暂停」，与主界面自相矛盾。
     */
    @Test
    fun `在线未通话切后台仍是待机而不是闭麦`() {
        val online = ConnState().connected(true)
        assertEquals(ConnStatusKind.IDLE, connStatusKind(online, micOn = false, busyOwner = "none"))
        assertEquals(
            ConnStatusKind.IDLE,
            connStatusKind(online, micOn = false, busyOwner = "none", micAllowed = false),
        )
    }

    /**
     * 回归防：通话意图还在、只是切后台让出话筒（通话没挂断），
     * 必须报「暂停」，不能报成聆听/说话（那是在撒谎说还在听）。
     */
    @Test
    fun `想通话但界面让出话筒时报暂停`() {
        assertEquals(
            ConnStatusKind.SUSPENDED,
            connStatusKind(ConnState().connected(true), micOn = true, busyOwner = "none", micAllowed = false),
        )
    }

    /** 连接相位优先于通话态：没连上时不许报「已暂停/被占用」。 */
    @Test
    fun `未连接时任何麦克风组合都先说未连接`() {
        for (mic in listOf(true, false)) {
            for (owner in listOf("self", "other", "none")) {
                for (allowed in listOf(true, false)) {
                    assertEquals(
                        ConnStatusKind.OFFLINE,
                        connStatusKind(ConnState(), mic, owner, allowed),
                    )
                }
            }
        }
    }

    /** 读屏只播粗粒度状态：思考/转写/待机一律不播，免得读屏一秒一句。 */
    @Test
    fun `读屏只播粗粒度状态`() {
        assertEquals(A11yCue.NONE, a11yCue(ConnStatusKind.TURN, "thinking"))
        assertEquals(A11yCue.NONE, a11yCue(ConnStatusKind.TURN, "transcribing"))
        assertEquals(A11yCue.NONE, a11yCue(ConnStatusKind.TURN, "idle"))
        assertEquals(A11yCue.LISTENING, a11yCue(ConnStatusKind.TURN, "listening"))
        assertEquals(A11yCue.SPEAKING, a11yCue(ConnStatusKind.TURN, "speaking"))
        assertEquals(A11yCue.OFFLINE, a11yCue(ConnStatusKind.OFFLINE, "idle"))
        assertEquals(A11yCue.CONNECTING, a11yCue(ConnStatusKind.CONNECTING, "idle"))
        assertEquals(A11yCue.CONNECTING, a11yCue(ConnStatusKind.RETRYING, "idle"))
        assertEquals(A11yCue.PAUSED, a11yCue(ConnStatusKind.PAUSED, "thinking"))
        assertEquals(A11yCue.PAUSED, a11yCue(ConnStatusKind.SUSPENDED, "speaking"))
        // 在线但没通话：不许播（否则会被误当成「已挂断」）
        assertEquals(A11yCue.NONE, a11yCue(ConnStatusKind.IDLE, "idle"))
    }

    /** 相位 → 灯色：顶栏小点与设置卡共用同一张表（旧实现两处各写一遍）。 */
    @Test
    fun `三相位对应三张灯色`() {
        assertEquals(R.color.state_ok, connPhaseColorRes(ConnPhase.ONLINE))
        assertEquals(R.color.dot_transcribing, connPhaseColorRes(ConnPhase.CONNECTING))
        assertEquals(R.color.state_err, connPhaseColorRes(ConnPhase.OFFLINE))
    }

    /** 未知相位（null）按离线，不出现「无灯色」的空档。 */
    @Test
    fun `未知相位按离线`() {
        assertEquals(R.color.state_err, connPhaseColorRes(null))
    }

    /** 三相位灯色必须互不相同，否则状态灯失去区分力。 */
    @Test
    fun `三相位灯色互不相同`() {
        val colors = listOf(ConnPhase.ONLINE, ConnPhase.CONNECTING, ConnPhase.OFFLINE)
            .map(::connPhaseColorRes)
        assertEquals(colors.size, colors.toSet().size)
    }

    /** 所有组合都必须落到确定的类别上（防止以后新增分支漏映射）。 */
    @Test
    fun `状态组合全表没有歧义`() {
        val online = ConnState().connected(true)
        assertEquals(ConnStatusKind.PAUSED, connStatusKind(online, true, "other", true))
        // 后台又碰上被占用：仍报「暂停」（两个原因都不该报轮次）
        assertEquals(ConnStatusKind.SUSPENDED, connStatusKind(online, true, "other", false))
        assertEquals(ConnStatusKind.TURN, connStatusKind(online, true, "none", true))
        assertEquals(ConnStatusKind.TURN, connStatusKind(online, true, "self", true))
        assertEquals(ConnStatusKind.IDLE, connStatusKind(online, false, "other", true))
        assertEquals(ConnStatusKind.IDLE, connStatusKind(online, false, "self", true))
    }

    @Test
    fun `断线原因随重连保留，连上即清空`() {
        val off = ConnState().connected(false, DisconnectReason.AUTH)
        assertEquals(DisconnectReason.AUTH, off.reason)
        val retrying = off.connecting(1)
        assertEquals(DisconnectReason.AUTH, retrying.reason)   // 重连中仍要告诉用户为什么
        assertNull(retrying.connected(true).reason)            // 连上就清
    }

    @Test
    fun `重连中带原因时状态条追加原因指令`() {
        val cmds = reduceConn(ConnState(ConnPhase.CONNECTING, 2, DisconnectReason.NETWORK), true, "none", "idle")
        assertEquals(UiCommand.StatusReason(R.string.conn_reason_network), cmds.cmd<UiCommand.StatusReason>())
    }

    @Test
    fun `没有原因时不得凭空造原因指令`() {
        val cmds = reduceConn(ConnState(ConnPhase.CONNECTING, 2), true, "none", "idle")
        assertNull(cmds.cmd<UiCommand.StatusReason>())
    }

    @Test
    fun `放弃重连后仍要说明为什么断`() {
        // 鉴权失败会 userClosed、不再重连：离线态是唯一能告诉用户原因的机会
        val cmds = reduceConn(ConnState(ConnPhase.OFFLINE, 3, DisconnectReason.AUTH), false, "none", "idle")
        assertEquals(UiCommand.StatusReason(R.string.conn_reason_auth), cmds.cmd<UiCommand.StatusReason>())
    }
}
