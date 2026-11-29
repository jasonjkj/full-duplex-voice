package com.zhiqiu.voice.common.listener

/** 页面 Binder：装配期接线，宿主销毁时一次解绑。 */
interface PageBinder {
    fun detach()
}

/**
 * 页面 Binder 登记表。
 *
 * **只提供工厂注册 [bind]**：构造与入册是一步（`bind { ChatBinder(...) }`），
 * 「构造出来了却忘了入册」在类型层写不出来；宿主 `onDestroy` 一次 [detachAll] 摘完。
 *
 * 例外安全（2026-11-05 审计）：任何一个 Binder 在 [PageBinder.detach] 里抛错，
 * 都不许拖累其它 Binder，也不许把册留在半清状态 —— 用 `runCatching` 逐个兜住，
 * `finally` 保证册一定清空（否则第二轮会重复解绑已经摘干净的 Binder）。
 */
class BinderRegistry {
    private val binders = ArrayList<PageBinder>()

    /** 构造并入册；返回同类型实例，供页面装配继续调 `setup()` 等。 */
    fun <T : PageBinder> bind(factory: () -> T): T {
        val binder = factory()
        binders.add(binder)
        return binder
    }

    /** 一次解绑全部：单个失败不影响其它，且无论如何都清空册。 */
    fun detachAll() {
        try {
            binders.forEach { runCatching { it.detach() } }
        } finally {
            binders.clear()
        }
    }

    val size: Int get() = binders.size
}
