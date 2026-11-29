package com.zhiqiu.voice.common.listener

/**
 * 页面监听器生命周期作用域（V2 Binder 的解绑核心；纯 Kotlin，JVM 可测）。
 *
 * 为什么需要：`setup*` 搬进普通 Binder 类后，闭包会长期持有 Activity 侧的
 * store / service / host 引用。没有显式解绑，Activity 销毁后仍可能被监听器拖住。
 *
 * 语义（主人拍板的五条）：
 *  1. [detach] 幂等：重复调用不抛、解绑动作只执行一次；
 *  2. 解绑动作按登记**逆序**执行（后注册的先摘）；
 *  3. [detach] 之后 [guard] 包装的回调一律 no-op（不 NPE、不静默执行业务）；
 *  4. 解绑后再登记的动作**立即执行**（避免漏摘造成泄漏）；
 *  5. 本类不持有任何业务状态，只有「是否已解绑」一个布尔。
 */
class ListenerScope {

    private val detachers = ArrayList<() -> Unit>()
    private var detached = false

    /** 是否仍可执行回调（解绑后为 false）。 */
    val alive: Boolean get() = !detached

    /** 无参回调闸门：解绑前原样执行，解绑后 no-op。 */
    fun guard(block: () -> Unit): () -> Unit = { if (!detached) block() }

    /** 单参回调闸门。 */
    fun <A> guard(block: (A) -> Unit): (A) -> Unit = { if (!detached) block(it) }

    /** 双参回调闸门（View 的 focus / checked 监听器都是这个形态）。 */
    fun <A, B> guard(block: (A, B) -> Unit): (A, B) -> Unit = { a, b -> if (!detached) block(a, b) }

    /** 登记一个解绑动作；若已解绑则立即执行。 */
    fun onDetach(action: () -> Unit) {
        if (detached) action() else detachers.add(action)
    }

    /**
     * 解绑：幂等；逆序执行且只执行一次。
     *
     * 例外安全（2026-11-05 审计）：先执行、后在 `finally` 里置位并清空。
     * 旧实现先置 `detached = true` 再执行 —— 中途任一动作抛错，剩下的动作永远不再执行，
     * 且重试也被 `if (detached) return` 挡掉（永久无法重试）。单个动作失败也不拖累其它动作。
     */
    fun detach() {
        if (detached) return
        try {
            for (i in detachers.indices.reversed()) {
                runCatching { detachers[i]() }
            }
        } finally {
            detached = true
            detachers.clear()
        }
    }
}
