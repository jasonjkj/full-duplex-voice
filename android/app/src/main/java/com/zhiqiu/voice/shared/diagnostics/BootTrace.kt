package com.zhiqiu.voice.shared.diagnostics

import android.content.Context
import java.io.File

/**
 * 启动脚印：在 onCreate 的每一步打个点，**走完就删**。
 *
 * 为什么不能只靠异常栈：有一类「白屏闪退」压根没有 Java 异常 ——
 * inflate 崩在 native 层、OOM、被系统按 FGS 规则杀掉…… 这些情况下
 * `UncaughtExceptionHandler` 一个字都收不到，只会留下一个「上次没启动完」的事实。
 *
 * ## 两个文件（这是踩过的坑，别再合并成一个）
 *  - `boot.txt`（CUR）  ：**本轮**脚印，每步覆盖，走到 onCreate 末尾就删掉；
 *  - `boot_prev.txt`（PREV）：**上一轮**没走完的最后一步。
 *
 * 之前只有一个文件，`App.onCreate` 的第一次 mark 就把上一轮脚印覆盖成本轮的
 * `app` 了；再加上 `MainActivity` 在跳转前就 `done()` 删文件，
 * 用户打开崩溃页看到的是「最后一步：」后面一片空白 —— 等于白做。
 * 所以：**进程内第一次 mark 时把残留的 CUR 滚存成 PREV**，然后才开始覆盖。
 *
 * 用法（顺序即线索）：
 *   App.onCreate  → mark("app")
 *   MainActivity  → mark("store") / mark("chat") / … 每步一个
 *   onCreate 末尾 → done()        ← 本轮成功
 *   启动时门禁    → takeStuck()   ← 取走上轮脚印（取走即清，不会反复弹）
 */
object BootTrace {

    private const val CUR = "boot.txt"
    private const val PREV = "boot_prev.txt"

    /** 只在本进程第一次 mark 时滚存一次，之后所有 mark 都是覆盖本轮。 */
    private var rolled = false

    private fun cur(ctx: Context) = File(ctx.filesDir, CUR)
    private fun prev(ctx: Context) = File(ctx.filesDir, PREV)

    fun mark(ctx: Context, step: String) {
        try {
            if (!rolled) {
                rolled = true
                roll(ctx)
            }
            cur(ctx).writeText(step)
        } catch (_: Exception) {
            // 打点失败绝不能影响启动本身
        }
    }

    /** 把上一轮残留的脚印挪到 PREV，避免被本轮的 "app" 覆盖掉。 */
    private fun roll(ctx: Context) {
        val c = cur(ctx)
        if (!c.exists()) return
        try {
            prev(ctx).writeText(c.readText())
        } catch (_: Exception) {
        }
        c.delete()
    }

    /** onCreate 全部走完调用：删掉本轮标记，表示这次启动成功。 */
    fun done(ctx: Context) {
        try {
            cur(ctx).delete()
        } catch (_: Exception) {
        }
    }

    /**
     * 取走「上次没走完的最后一步」。
     *
     * 取走即清（PREV + CUR 一起删），这样崩溃页只弹一次：
     * 用户看过之后下次打开就是正常界面，不会每次启动都被拦一下。
     *
     * @return 上轮最后一步的步名；空串表示上次启动是完整的（没崩）。
     */
    fun takeStuck(ctx: Context): String {
        val p = prev(ctx)
        if (!p.exists()) return ""
        val s = try {
            p.readText().trim()
        } catch (_: Exception) {
            ""
        }
        try {
            p.delete()
            cur(ctx).delete()
        } catch (_: Exception) {
        }
        return s
    }

    /** 不动文件，只读上轮脚印（崩溃页在没拿到 Intent extra 时兜底用）。 */
    fun readPrev(ctx: Context): String = try {
        prev(ctx).readText().trim()
    } catch (_: Exception) {
        ""
    }

    /** 清掉所有痕迹（用户点「清空并继续」时）。 */
    fun clear(ctx: Context) {
        try {
            cur(ctx).delete()
            prev(ctx).delete()
        } catch (_: Exception) {
        }
    }

    /** 步名 → 人话。用户看不懂 "inflate"，但看得懂「卡在加载界面」。 */
    fun label(step: String): String = when (step) {
        "app" -> "进程起来了，还没进界面（Application.onCreate）"
        "create" -> "进了界面，onCreate 第一句之后"
        "inflate" -> "**加载界面时崩**（布局 inflate 完成之前）"
        "bind" -> "布局出来了，绑定控件时崩"
        "store" -> "读会话记录（sessions.json）时崩"
        "chat" -> "搭聊天页时崩"
        "sessions" -> "搭会话列表页时崩"
        "settings" -> "搭设置页时崩"
        "nav" -> "接底部导航时崩"
        "load" -> "恢复上次会话时崩"
        "perms" -> "申请权限 / 启动语音服务时崩"
        "" -> "（没有脚印 —— 上次启动是完整的，或文件已被清掉）"
        else -> step
    }
}
