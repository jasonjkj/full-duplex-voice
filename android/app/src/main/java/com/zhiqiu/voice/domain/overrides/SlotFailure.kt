package com.zhiqiu.voice.domain.overrides

/**
 * 档位装配失败提示的判定（纯函数 + 一次去重，可 JVM 测）。
 *
 * 2026-11-14 主人拍板：用户选的 ASR / TTS / LLM 档可能是有额度或付费的一档，
 * 服务端装配失败时**不自动换档**，只下发 `error(code=asr|tts|llm)`；
 * 客户端据此弹一次提示框，请用户自己到设置里改选其它档。
 *
 * 判定留在这里、弹窗渲染留在宿主（MainActivity），与「判定归域、渲染留宿主」一致。
 */
object SlotFailure {
    /** 会触发「去设置里切档」弹窗的错误码；其余服务端错误照旧只进日志。 */
    val CODES: Set<String> = setOf("asr", "tts", "llm")

    /** 错误码 → 要提示的槽位；不是档位失败 → null。 */
    fun of(code: String?): String? = if (code != null && code in CODES) code else null

    /**
     * 同一次连接内每个槽位只弹一次：服务端每轮都可能重报同一个失败（如大脑档），
     * 不能让用户被同一个弹窗反复打断；重连（新的 ready）时 [reset] 重新计数。
     */
    class Once {
        private val shown = HashSet<String>()

        /** 这次该弹 → 返回槽位并记账；已经弹过 / 不是档位失败 → null。 */
        fun claim(code: String?): String? {
            val slot = of(code) ?: return null
            return if (shown.add(slot)) slot else null
        }

        fun reset() {
            shown.clear()
        }
    }
}
