package com.zhiqiu.voice.shared.platform

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import androidx.core.content.FileProvider
import java.io.File

/**
 * 与业务无关的系统动作（剪贴板 / 分享 / 用系统查看器打开文件 / 拉起安装器）。
 *
 * 为什么单列：这些代码原来散在 Activity 的 `logsHost`、`openInbound` 与 `UpdateChecker.install`
 * 里，既不属于任何页面，也不属于传输域；抽成纯函数后调用方不再需要自己拼 Intent。
 */

/** 复制文本到剪贴板（沿用调用方给的标签）。 */
fun copyText(context: Context, label: String, text: String) {
    val cm = context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
    cm.setPrimaryClip(ClipData.newPlainText(label, text))
}

/** 拉起系统分享面板分享纯文本。 */
fun shareText(context: Context, text: String, subject: String, chooserTitle: String) {
    val send = Intent(Intent.ACTION_SEND).apply {
        type = "text/plain"
        putExtra(Intent.EXTRA_SUBJECT, subject)
        putExtra(Intent.EXTRA_TEXT, text)
    }
    context.startActivity(Intent.createChooser(send, chooserTitle))
}

/** [openFile] 的结果：打开成功 / 系统里没有能处理该类型（或该文件不存在）的应用。 */
enum class OpenFileResult { OPENED, NO_HANDLER }

/** 交给系统查看器打开本机文件（图片/视频/安装包）。 */
fun openFile(context: Context, file: File, mime: String): OpenFileResult {
    val uri = FileProvider.getUriForFile(context, "${context.packageName}.files", file)
    val intent = Intent(Intent.ACTION_VIEW)
        .setDataAndType(uri, mime)
        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
    return try {
        context.startActivity(intent)
        OpenFileResult.OPENED
    } catch (_: android.content.ActivityNotFoundException) {
        OpenFileResult.NO_HANDLER
    }
}

/** 拉起系统安装器（非 root 无法静默安装，必须用户点确认）；无安装器时抛错由调用方提示。 */
fun installApk(context: Context, apk: File) {
    val uri = FileProvider.getUriForFile(context, "${context.packageName}.files", apk)
    context.startActivity(
        Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(uri, "application/vnd.android.package-archive")
            addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
    )
}
