package com.zhiqiu.voice.shared.status

/**
 * D1：render 派发顺序契约（纯数据，JVM 可测）。
 *
 * 判据（主人拍板）：出现顺序矛盾时，**以用户看到的最终状态为准**，不以代码谁先谁后为准。
 *
 * 契约四条：
 *  1. 事件内的业务赋值（lastState / micOn / connState / busyOwner）必须先于任何表面计算；
 *  2. 同一事件里，共享同步面按本表顺序执行；表里没列的面不许在该事件里顺手改；
 *  3. 同一视图只允许一次写入，若有多处来源，后写者必须就是最终值；
 *  4. 载荷相关副作用（聊天步骤、诊断文本、思考条、断链清理）不进入本表，按原位置执行。
 *
 * 为什么这么定：这些同步面写的是**互不依赖的 View**（状态条 / 麦克风键 / 占用面板 /
 * 连接卡 / 涟漪 / 日志），任意顺序的最终像素都一样；统一成一张表后，「谁先谁后」
 * 不再是散落在 16 个分支里的隐式约定，而是可断言的数据。
 */
enum class RenderKind {
    STATE, META, LOG, USER, AI_DELTA, AI_DONE, INBOUND_MEDIA, AI_AUDIO,
    AUDIO_RES, SESSION_ID, HANGUP, OVERRIDES, LEVEL, PLAY_LEVEL,
    CONNECTING, CONNECTED,
}

/** 载荷无关的共享同步面。 */
enum class RenderSurface { RIPPLE, STATUS, SPEAK, BUSY, MIC, UI, CONN, LOGS }

/**
 * 每个事件涉及的共享同步面（有序）。空列表 = 该事件不碰这些面。
 *
 * 注意：MIC 内部会顺带刷新标题与涟漪，所以 HANGUP / CONNECTING / CONNECTED 里
 * 不再单列 RIPPLE；AUDIO_RES / STATE 才有独立涟漪。
 */
fun renderSurfaces(kind: RenderKind): List<RenderSurface> = when (kind) {
    RenderKind.STATE -> listOf(RenderSurface.RIPPLE, RenderSurface.STATUS, RenderSurface.SPEAK)
    RenderKind.META -> listOf(RenderSurface.STATUS, RenderSurface.SPEAK)
    RenderKind.AUDIO_RES ->
        listOf(RenderSurface.BUSY, RenderSurface.STATUS, RenderSurface.SPEAK, RenderSurface.RIPPLE)
    RenderKind.HANGUP -> listOf(RenderSurface.MIC, RenderSurface.STATUS, RenderSurface.SPEAK)
    RenderKind.CONNECTING, RenderKind.CONNECTED ->
        listOf(RenderSurface.MIC, RenderSurface.UI, RenderSurface.CONN, RenderSurface.STATUS, RenderSurface.LOGS)
    else -> emptyList()
}
