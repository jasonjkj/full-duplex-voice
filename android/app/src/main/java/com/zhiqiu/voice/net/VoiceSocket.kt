package com.zhiqiu.voice.net

import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import okio.ByteString.Companion.toByteString
import java.util.concurrent.TimeUnit

/**
 * OkHttp WebSocket 封装（spec §5.5 清单：OkHttp 支持 text/binary 帧与自定义 header，token 走 Bearer）。
 *
 * 只负责搬运，不做协议判断——那是 `VoiceEngine` 的事。回调在 OkHttp 的读线程，
 * 上层自己决定要不要切主线程。
 *
 * ## 两条硬约束（2026-11-01 断连事故后加的）
 *
 * 1. **没 open 就不许发**：OkHttp 的 `send()` 在握手完成前会把帧排队，
 *    先排进去的那一帧就是服务端看到的首帧 —— 一个 ping / playback_done 抢在
 *    hello 前面，服务端立刻按「首帧必须是 hello」关闭连接（线上实测的 Socket closed）。
 *    所以这里 open=false 时一律返回 false，**绝不排队**。
 * 2. **旧 socket 的回调一律作废**：每次 connect/close 抬高 `gen`，
 *    迟到的 onClosed/onFailure 不再通知上层，避免一次断线触发多轮重连。
 */
class VoiceSocket(private val listener: Listener) {

    interface Listener {
        fun onOpen()
        fun onText(text: String)
        fun onBinary(bytes: ByteArray)
        fun onFailure(msg: String)
        fun onClosed(code: Int, reason: String)
    }

    private val client = OkHttpClient.Builder()
        .pingInterval(
            25,
            TimeUnit.SECONDS
        )   // 协议层心跳；应用层 JSON ping 由 engine 发
        .readTimeout(0, TimeUnit.MILLISECONDS)  // WS 长连接不设读超时
        .build()

    @Volatile
    private var ws: WebSocket? = null

    @Volatile
    private var open = false

    @Volatile
    private var gen = 0

    @Synchronized
    fun connect(url: String, token: String?) {
        val myGen = gen + 1
        gen = myGen
        open = false
        ws = null
        val req = Request.Builder()
            .url(url)
            .apply {
                if (!token.isNullOrBlank()) addHeader("Authorization", "Bearer $token")
            }
            .build()
        val created = client.newWebSocket(req, object : WebSocketListener() {
            override fun onOpen(webSocket: WebSocket, response: Response) {
                if (myGen != gen) {
                    webSocket.cancel()
                    return
                }
                // 先回填 ws 再回调：杜绝「newWebSocket 还没返回、onOpen 已到」时
                // 上层 send(hello) 拿不到 socket 的竞态。
                ws = webSocket
                open = true
                listener.onOpen()
            }

            override fun onMessage(webSocket: WebSocket, text: String) {
                if (myGen != gen) return
                listener.onText(text)
            }

            override fun onMessage(webSocket: WebSocket, bytes: ByteString) {
                if (myGen != gen) return
                listener.onBinary(bytes.toByteArray())
            }

            // 关闭只上报一次：OkHttp 会先 onClosing 再 onClosed，两个都转发的话
            // 引擎每次断线会触发两次重连 → 2^n 条并发 socket（线上实测日志每秒几十条）。
            override fun onClosing(webSocket: WebSocket, code: Int, reason: String) = Unit

            override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                if (myGen != gen) return
                open = false
                listener.onClosed(code, reason)
            }

            override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                if (myGen != gen) return
                open = false
                listener.onFailure(t.message ?: "unknown")
            }
        })
        if (myGen == gen) ws = created
    }

    /** 握手是否已完成（open 之后才允许上行任何帧）。 */
    fun isOpen(): Boolean = open

    /** 上行二进制帧（裸 PCM16LE）；返回 false 表示未连接或队列已满（丢帧，不影响后续）。 */
    fun send(bytes: ByteArray): Boolean =
        if (!open) false else ws?.send(bytes.toByteString()) ?: false

    fun send(json: String): Boolean = if (!open) false else ws?.send(json) ?: false

    fun close() {
        gen++          // 让旧 socket 的全部回调失效（关闭只由我们自己收尾）
        open = false
        try {
            ws?.cancel()
        } catch (_: Exception) {
        }
        ws = null
    }
}
