package com.zhiqiu.voice.media

import com.zhiqiu.voice.inboundName
import java.io.File

/**
 * 服务端推来的媒体落盘（I1，纯 Java IO，无 Context / View / Service，JVM 可测）。
 *
 * 为什么单独抽：`saveInbound` 里目录创建、时间戳前缀、扩展名补齐、写字节原本与
 * 线程切换、会话归属、Adapter 刷新混在一个方法里，「文件在哪 / 叫什么」只能现场验。
 *
 * 只做一件事：**给定目录，把字节按命名规则写成一个文件并返回它**。
 * 失败照旧抛出，由调用方决定 toast 文案（本类不碰文案，也不碰线程）。
 *
 * @param dir 目标目录（通常是 `filesDir/inbound-media`），不存在会自动创建。
 * @param clock 时间戳来源，测试可注入；生产用当前毫秒。
 */
class MediaSink(
    private val dir: File,
    private val clock: () -> Long = { System.currentTimeMillis() },
) {

    /** 落盘并返回最终文件（命名规则与 `inboundName` 一致：时间戳-安全名[.ext]）。 */
    fun save(name: String, kind: String, bytes: ByteArray): File {
        dir.mkdirs()
        val named0 = inboundName(name, kind)
        val file = File(dir, "${clock()}-${named0.safeBase}")
        val named = if (file.extension.equals(named0.ext, true)) file
        else File(dir, "${file.name}.${named0.ext}")
        named.writeBytes(bytes)
        return named
    }
}
