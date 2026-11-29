package com.zhiqiu.voice.net

import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Build
import com.zhiqiu.voice.data.Prefs
import com.zhiqiu.voice.shared.platform.installApk
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.security.MessageDigest
import java.util.concurrent.TimeUnit

/** 服务端 `/api/update` 下发的清单（字段与 `gateway/core/update.py` 对齐）。 */
data class UpdateInfo(
    val versionCode: Int,
    val versionName: String,
    val size: Long,
    val sha256: String,
    val apkUrl: String,
)

/** 检查结果：二态之外还要能区分「没有新版」和「检查失败」，三者对用户是不同的提示。 */
sealed class CheckResult {
    data class Found(val info: UpdateInfo) : CheckResult()
    object NoUpdate : CheckResult()
    data class Failed(val message: String) : CheckResult()
}

/**
 * 检查更新 / 下载 / 拉起安装（临时方案：更新源 = 局域网内那台语音服务）。
 *
 * 地址与 token 全部沿用现有连接配置（[Prefs.host] / [Prefs.token]），App 里不新增任何凭据：
 * 服务端自己从 GitHub 拉包，手机只认内网服务。IP 变了改高级区覆盖项即可，这里自动跟随。
 */
object UpdateChecker {

    private val client = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS)
        .readTimeout(60, TimeUnit.SECONDS)
        .build()

    /**
     * `ws://ip:8320/ws` → `http://ip:8320`；`wss://` → `https://`。
     * 更新接口与服务同 host 不同路径，所以只换 scheme、去掉 `/ws` 尾巴。
     */
    fun httpBase(host: String): String {
        val h = host.trim().trimEnd('/')
        val base = when {
            h.startsWith("wss://") -> "https://" + h.removePrefix("wss://")
            h.startsWith("ws://") -> "http://" + h.removePrefix("ws://")
            h.startsWith("https://") || h.startsWith("http://") -> h
            else -> "http://$h"
        }.trimEnd('/')
        return base.removeSuffix("/ws")
    }

    /** 阻塞调用（请在后台线程跑）。 */
    fun check(ctx: Context, currentCode: Int): CheckResult {
        val url = httpBase(Prefs.host(ctx)) + "/api/update?versionCode=" + currentCode
        val req = Request.Builder().url(url).apply {
            val token = Prefs.token(ctx)
            if (token.isNotBlank()) addHeader("Authorization", "Bearer $token")
        }.build()
        return try {
            client.newCall(req).execute().use { resp ->
                if (!resp.isSuccessful) return CheckResult.Failed("HTTP ${resp.code}")
                val o = JSONObject(resp.body?.string().orEmpty())
                // 服务端清单异常（dist 空/路径错）会显式 ok=false：这是「检查失败」，不是「没有新版」。
                // 老服务端没有 ok 字段，默认 true 保持兼容。
                if (!o.optBoolean("ok", true)) {
                    return CheckResult.Failed(o.optString("error").ifBlank { "服务端清单异常" })
                }
                if (!o.optBoolean("hasUpdate", false)) {
                    CheckResult.NoUpdate
                } else {
                    val sha = o.optString("sha256", "").trim()
                    // 空 sha256 = 清单不完整：没有校验值的包**绝不下载**（否则等于没有校验）
                    if (sha.isEmpty()) return CheckResult.Failed("清单缺少 SHA-256，拒绝更新")
                    CheckResult.Found(
                        UpdateInfo(
                            versionCode = o.optInt("versionCode", 0),
                            versionName = o.optString("versionName", "?"),
                            size = o.optLong("size", 0L),
                            sha256 = sha,
                            apkUrl = o.optString("apkUrl", ""),
                        )
                    )
                }
            }
        } catch (e: Exception) {
            CheckResult.Failed(e.message ?: e.javaClass.simpleName)
        }
    }

    /**
     * 下载到 `cacheDir/update/`，返回落地文件。**SHA-256 不符直接删包并抛错**，
     * 绝不把来路不明的字节交给系统安装器。`onProgress(done, total)` 在后台线程回调。
     */
    fun download(ctx: Context, info: UpdateInfo, onProgress: (Long, Long) -> Unit): File {
        if (UpdateRequirement.APK_URL in missingUpdateRequirements(info)) {
            throw IOException("清单缺少 apkUrl")
        }
        val dir = File(ctx.cacheDir, "update").apply { mkdirs() }
        val out = File(dir, info.apkUrl.substringAfterLast('/'))
        if (out.exists()) out.delete()

        val req = Request.Builder().url(httpBase(Prefs.host(ctx)) + info.apkUrl).apply {
            val token = Prefs.token(ctx)
            if (token.isNotBlank()) addHeader("Authorization", "Bearer $token")
        }.build()

        client.newCall(req).execute().use { resp ->
            if (!resp.isSuccessful) throw IOException("HTTP ${resp.code}")
            val body = resp.body ?: throw IOException("空响应")
            val total = body.contentLength().takeIf { it > 0 } ?: info.size
            body.byteStream().use { input ->
                out.outputStream().use { output ->
                    val buf = ByteArray(8192)
                    var done = 0L
                    while (true) {
                        val n = input.read(buf)
                        if (n < 0) break
                        output.write(buf, 0, n)
                        done += n
                        onProgress(done, total)
                    }
                }
            }
        }

        // 空 sha 一律判不通过（旧实现的 `if (want.isNotEmpty())` 让空校验值直接放行，
        // 等于「清单没给 sha 就跳过校验」；这是唯一完整性校验，不能有绕过口）
        if (UpdateRequirement.SHA256 in missingUpdateRequirements(info)) {
            out.delete()
            throw IOException("清单缺少 SHA-256，拒绝安装")
        }
        if (!shaAccepted(info.sha256, sha256(out))) {
            out.delete()
            throw IOException("SHA-256 校验失败")
        }
        return out
    }

    /** 校验判定（纯函数，JVM 可测）：空/缺失的期望值一律视为不通过。 */
    internal fun shaAccepted(wantHex: String, gotHex: String): Boolean {
        val want = wantHex.trim().lowercase()
        if (want.isEmpty()) return false
        return gotHex.trim().lowercase() == want
    }

    /** Android 8+ 需要用户按应用授予「安装未知应用」；没有就先去系统设置页。 */
    fun canInstall(ctx: Context): Boolean =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O)
            ctx.packageManager.canRequestPackageInstalls()
        else true

    fun openInstallSettings(ctx: Context) {
        try {
            ctx.startActivity(
                Intent(android.provider.Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES)
                    .setData(Uri.parse("package:${ctx.packageName}"))
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            )
        } catch (_: Exception) {
        }
    }

    /** 交给系统安装器（非 root 无法静默安装，这一步必须用户点确认）。 */
    fun install(ctx: Context, apk: File) = installApk(ctx, apk)

    private fun sha256(f: File): String {
        val md = MessageDigest.getInstance("SHA-256")
        f.inputStream().use { input ->
            val buf = ByteArray(8192)
            while (true) {
                val n = input.read(buf)
                if (n < 0) break
                md.update(buf, 0, n)
            }
        }
        return md.digest().joinToString("") { "%02x".format(it) }
    }
}
