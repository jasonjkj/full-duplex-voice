package com.zhiqiu.voice.domain.overrides

/**
 * 按连接覆盖（hello.overrides）的纯业务规则：候选项、打断方式判定、回显校正。
 *
 * 三条都是**业务语义**（菜单是服务端真源、energy 才叫能量打断、服务端没接受的
 * 本地值必须清掉），且设置页与对话页共用，单列在这里避免两处各写一份。
 */

/**
 * 某一槽的候选项：**只有服务端菜单一份**。
 *
 * 没有本地白名单 —— 从未连上时菜单为空，客户端就**不渲染**该槽
 * （宁可不给入口，也不在客户端伪造一份 provider 列表）。
 */
fun overrideCandidates(menu: OverrideMenu, key: String): List<String> = menu.options(key)

/**
 * 关键词是否可作为打断手段：`keyword` 与 `auto` 都认（auto = 关键词或持续人声都能接管）；
 * `energy` / `off` 不该提示「说打断」。空串走服务端缺省 keyword。
 */
fun bargeIsKeyword(mode: String): Boolean =
    mode.isBlank() || mode == "keyword" || mode == "auto"

/**
 * ready 回显校正：本地存的选择服务端没接受时要清掉（回到「用默认」）。
 *
 * 返回新值；`null` = 不改。规则：
 * - 本地本来就没选（空串）→ 不改；
 * - 服务端实际生效值与本地一致 → 不改；
 * - 菜单里根本没有这一项，或本地值不在允许集合里 → 清成空串。
 */
fun correctedOverride(local: String, active: String?, allowed: List<String>?): String? {
    if (local.isBlank()) return null
    if (active == local) return null
    if (allowed == null || local !in allowed) return ""
    return null
}
