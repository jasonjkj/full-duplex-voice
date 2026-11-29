package com.zhiqiu.voice.shared.diagnostics

import android.content.Context
import android.os.Environment
import android.provider.MediaStore
import android.util.Log
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/** [CrashLog.launchGate] 的三种启动动作。 */
enum class LaunchGate { CRASH_PAGE, CLEAR_FOOTPRINT, NORMAL }

/**
 * 崩溃留痕：把未捕获异常的栈**写到本地文件**，下次启动自动弹出来看。
 *
 * ## 为什么要有这个
 * 本 App 跑在前台服务里、靠局域网连自建服务，真机上崩了**没有 adb 就拿不到
 * logcat**，等于瞎修。与其猜，不如让 App 自己把栈吐出来。
 *
 * ## 位置（**这是踩过的坑，别再犯**）
 * 栈先落在 `files/crash.txt`（`/data/data/com.zhiqiu.voice/files/`）——
 * 那是**应用沙盒**，没有 root / adb **连文件管理器都打不开**。
 * 所以光写文件没用：一是崩在启动时用户根本走不到设置页，二是看到了也拿不出来。
 * 因此配套两件事：
 *  1. `MainActivity.onCreate` **第一句**就检查，有栈就跳 [CrashActivity]（不再走
 *     剩下的 onCreate，所以哪怕崩溃点就在布局 inflate，也拿得到）；
 *  2. [export] 把栈另存到**公共下载目录**（API 29+ 走 MediaStore，无需权限），
 *     用户能用文件管理器打开、或分享出来。
 *
 * 纪律：
 *  - 只留**最近一条**，写完不动历史 —— 排查要的是最后一次现场。
 *  - **写失败不能二次崩**（磁盘满 / 权限问题）：整个写路径包 try/catch。
 *  - 写完**必须交还给系统默认处理器**，否则进程会「卡死不退出」，用户看到的是
 *    界面冻住而不是闪退，反而更难判断。
 */
object CrashLog {

    private const val FILE = "crash.txt"

    /**
     * 启动门禁该做什么（纯函数，JVM 可测）。
     *
     * **只有真实堆栈才进崩溃页**。旧实现把「只剩启动脚印」也当崩溃：正常退出、
     * 被系统回收都不会留脚印（[BootTrace.done] 在 onCreate 末尾已删），但**启动途中**
     * 被系统杀掉或被 FGS 规则掐断会留下一个「app/inflate」——那不是崩溃，拦用户
     * 一次就少一次正常使用，还会让人以为 App 坏了。仅剩脚印 → 正常启动并清掉。
     */
    fun launchGate(hasStack: Boolean, stuckStep: String): LaunchGate = when {
        hasStack -> LaunchGate.CRASH_PAGE
        stuckStep.isNotEmpty() -> LaunchGate.CLEAR_FOOTPRINT
        else -> LaunchGate.NORMAL
    }

    fun file(ctx: Context) = File(ctx.filesDir, FILE)

    fun has(ctx: Context) = file(ctx).exists() && file(ctx).length() > 0

    fun read(ctx: Context): String = try {
        file(ctx).readText()
    } catch (e: Exception) {
        "(读不到崩溃记录：${e.message})"
    }

    fun clear(ctx: Context) {
        try {
            file(ctx).delete()
        } catch (_: Exception) {
        }
    }

    /**
     * 另存一份到**公共下载目录**，返回给人看的位置描述（失败返回 null）。
     *
     * API 29+ 走 `MediaStore.Downloads`：不需要任何权限，文件直接出现在「下载」里。
     * API 26~28 退到应用专属外存 `Android/data/<pkg>/files/`（免权限，但 Android 11+
     * 起文件管理器也进不去，所以那条路径只是尽力而为，主通道是复制/分享）。
     */
    fun export(ctx: Context): String? {
        val text = read(ctx)
        if (text.isBlank()) return null
        return try {
            if (android.os.Build.VERSION.SDK_INT >= 29) {
                val cv = android.content.ContentValues().apply {
                    put(MediaStore.Downloads.DISPLAY_NAME, "zhiqiu-crash-${stamp()}.txt")
                    put(MediaStore.Downloads.MIME_TYPE, "text/plain")
                    put(MediaStore.Downloads.RELATIVE_PATH, Environment.DIRECTORY_DOWNLOADS)
                }
                val uri = ctx.contentResolver.insert(
                    MediaStore.Downloads.EXTERNAL_CONTENT_URI, cv
                ) ?: return null
                ctx.contentResolver.openOutputStream(uri)?.use {
                    it.write(text.toByteArray(Charsets.UTF_8))
                } ?: return null
                "下载/zhiqiu-crash-${stamp()}.txt"
            } else {
                val dir = ctx.getExternalFilesDir(null) ?: return null
                val f = File(dir, "zhiqiu-crash-${stamp()}.txt")
                f.writeText(text)
                f.absolutePath
            }
        } catch (e: Exception) {
            Log.w("zhiqiu", "导出崩溃日志失败：${e.message}")
            null
        }
    }

    private fun stamp() =
        SimpleDateFormat("MMdd-HHmmss", Locale.CHINA).format(Date())

    /** 在 [App] 里调用一次即可；返回 true 表示本次是由我们接住的崩溃。 */
    fun install(ctx: Context) {
        val prev = Thread.getDefaultUncaughtExceptionHandler()
        Thread.setDefaultUncaughtExceptionHandler { t, e ->
            write(ctx, t, e)
            prev?.uncaughtException(t, e)      // 交还系统：该闪退就闪退，别冻界面
        }
    }

    private fun write(ctx: Context, thread: Thread, e: Throwable) {
        try {
            val ts = SimpleDateFormat("yyyy-MM-dd HH:mm:ss", Locale.CHINA).format(Date())
            val body = buildString {
                appendLine("$ts  主线程=${thread.name}  v=${android.os.Build.VERSION.SDK_INT}")
                appendLine(Log.getStackTraceString(e))
                appendLine("---- 起因 ----")
                var c = e.cause
                while (c != null) {
                    appendLine(Log.getStackTraceString(c))
                    c = c.cause
                }
            }
            file(ctx).writeText(body)
        } catch (ignore: Exception) {
            // 留痕失败也不能再抛：这里抛就是递归崩溃
        }
    }
}
