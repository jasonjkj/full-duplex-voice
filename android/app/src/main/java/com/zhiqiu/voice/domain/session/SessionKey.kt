package com.zhiqiu.voice.domain.session

/**
 * 服务端签发的会话键（`ready.session_id` / reset 回执 `state.session_id`）的采纳规则。
 *
 * 唯一规则：**非空才采纳，空一律保持原值**。
 *  - 两条路径同一口径（不分叉）：ready 是握手应答，state 是 reset 换代回执，
 *    两者都是「服务端当前会话键」，客户端只负责记下来给下次 hello 用。
 *  - **不得清空**：非 reset 的 state 帧、老服务端都不带 `session_id`；这时本地已有的键
 *    必须原样保留，否则下一次自动重连退回本地 id，接不回刚被 reset 切过去的新链
 *    （Gateway 侧 conversation 仍是旧键 → 上下文在旧链上继续膨胀）。
 */
object SessionKey {

    /** @return 采纳后的键：`incoming` 非空白则用它，否则原样返回 `current`。 */
    fun adopt(current: String?, incoming: String?): String? =
        incoming?.takeIf { it.isNotBlank() } ?: current
}
