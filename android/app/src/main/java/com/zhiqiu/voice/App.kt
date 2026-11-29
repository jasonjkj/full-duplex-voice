package com.zhiqiu.voice

import android.app.Application
import com.zhiqiu.voice.shared.diagnostics.BootTrace
import com.zhiqiu.voice.shared.diagnostics.CrashLog

/**
 * Application：只做一件事 —— 装崩溃留痕。
 *
 * 必须有这个类的原因：未捕获异常的处理器是**进程级**的，装在 Activity 里的话，
 * 前台服务所在的同进程虽然也能覆盖，但 Activity 还没起来时崩就漏了。
 * 装在 Application 里最早、最全。
 */
class App : Application() {

    override fun onCreate() {
        super.onCreate()
        CrashLog.install(this)
        BootTrace.mark(this, "app")
    }
}
