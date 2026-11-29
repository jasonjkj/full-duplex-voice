package com.zhiqiu.voice.shared.status

import com.zhiqiu.voice.R

/** 断线原因：只回答「为什么断了」，决定状态条追加哪一句，不参与连接判定。 */
enum class DisconnectReason { NETWORK, SERVER_UNREACHABLE, AUTH, RETRY_EXHAUSTED }

/** WS 关闭码 → 原因。1000 正常关闭 = 无故障，返回 null，不报任何原因。 */
fun reasonFromClose(code: Int): DisconnectReason? = when (code) {
    4401, 4403 -> DisconnectReason.AUTH
    1011, 1013 -> DisconnectReason.SERVER_UNREACHABLE
    1005, 1006 -> DisconnectReason.NETWORK
    else -> null
}

/** 建链失败 → 原因：连不上/被拒算服务端不可达，其余算本地网络。 */
fun reasonFromFailure(msg: String?): DisconnectReason {
    val m = (msg ?: "").lowercase()
    return if ("refused" in m || "timed out" in m || "timeout" in m) {
        DisconnectReason.SERVER_UNREACHABLE
    } else {
        DisconnectReason.NETWORK
    }
}

fun reasonTextRes(reason: DisconnectReason): Int = when (reason) {
    DisconnectReason.NETWORK -> R.string.conn_reason_network
    DisconnectReason.SERVER_UNREACHABLE -> R.string.conn_reason_server
    DisconnectReason.AUTH -> R.string.conn_reason_auth
    DisconnectReason.RETRY_EXHAUSTED -> R.string.conn_reason_exhausted
}
