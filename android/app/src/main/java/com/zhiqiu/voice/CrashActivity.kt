package com.zhiqiu.voice

import android.content.Intent
import android.os.Bundle
import android.widget.Toast
import androidx.appcompat.app.AppCompatActivity
import com.zhiqiu.voice.shared.diagnostics.BootTrace
import com.zhiqiu.voice.shared.diagnostics.CrashLog

/**
 * 崩溃现场页：上一次的栈，直接摊在脸上。
 *
 * 存在理由：崩在启动时，用户**走不到设置页**，写在文件里的栈等于没有。
 * 所以 `MainActivity.onCreate` 第一句就判断 —— 有栈就跳这里，剩下的 onCreate
 * 一律不执行。这样**哪怕崩溃点就在布局 inflate**，下一次也一定拿得到栈。
 *
 * 三个出口（都要能用，因为不知道用户当时手边有什么）：
 *  - **分享**：发给微信/邮件，最快到我这儿；
 *  - **存到下载**：文件管理器能打开（API 29+ 走 MediaStore，免权限）；
 *  - **清空并继续**：拿完了就别再挡路。
 */
class CrashActivity : AppCompatActivity() {

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        setContentView(R.layout.activity_crash)

        // 两条线索都要显示：
        //  - 有异常 → 栈（最有用）
        //  - 没异常但上次没启动完（native 崩 / OOM / 被系统杀）→ 只剩脚印，至少知道死在哪一步
        val stack = CrashLog.read(this)
        // takeStuck() 取走即清：看过这一次，下次启动就是正常界面，不会反复被拦。
        // 兜底读 prev/cur，防止极端情况下文件已被别的路径清掉。
        val raw = BootTrace.takeStuck(this).ifEmpty { BootTrace.readPrev(this) }
        val step = BootTrace.label(raw)
        val text = buildString {
            appendLine("最后一步：$step")
            if (raw.isNotEmpty()) appendLine("（步名：$raw）")
            appendLine()
            if (stack.isNotBlank()) {
                appendLine("---- 异常栈 ----")
                appendLine(stack)
            } else {
                appendLine("（没有捕获到 Java 异常 —— 可能是 inflate 崩、OOM 或被系统杀。")
                appendLine("  看上面的「最后一步」判断死在哪儿。）")
            }
        }
        findViewById<android.widget.TextView>(R.id.tvCrash).text = text

        findViewById<android.widget.Button>(R.id.btnShare).setOnClickListener {
            val i = Intent(Intent.ACTION_SEND).apply {
                type = "text/plain"
                putExtra(Intent.EXTRA_SUBJECT, "知秋语音 崩溃栈")
                putExtra(Intent.EXTRA_TEXT, text)
            }
            try {
                startActivity(Intent.createChooser(i, getString(R.string.crash_share)))
            } catch (_: Exception) {
                toast("没有可用的分享目标")
            }
        }

        findViewById<android.widget.Button>(R.id.btnSave).setOnClickListener {
            val where = CrashLog.export(this)
            toast(if (where != null) "已存到：$where" else "保存失败（用复制/分享吧）")
        }

        findViewById<android.widget.Button>(R.id.btnContinue).setOnClickListener {
            CrashLog.clear(this)
            BootTrace.clear(this)
            startActivity(Intent(this, MainActivity::class.java))
            finish()
        }
    }

    private fun toast(s: String) = Toast.makeText(this, s, Toast.LENGTH_SHORT).show()
}
