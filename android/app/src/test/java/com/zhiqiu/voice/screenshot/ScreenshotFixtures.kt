package com.zhiqiu.voice.screenshot

import android.content.res.ColorStateList
import android.text.SpannableString
import android.text.Spanned
import android.text.style.ForegroundColorSpan
import android.text.style.RelativeSizeSpan
import android.view.LayoutInflater
import android.view.View
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.TextView
import androidx.recyclerview.widget.LinearLayoutManager
import androidx.recyclerview.widget.RecyclerView
import app.cash.paparazzi.DeviceConfig
import com.android.resources.Density
import com.android.resources.NightMode
import com.google.android.material.appbar.MaterialToolbar
import com.google.android.material.bottomnavigation.BottomNavigationView
import com.google.android.material.color.MaterialColors
import com.google.android.material.floatingactionbutton.FloatingActionButton
import com.google.android.material.materialswitch.MaterialSwitch
import com.google.android.material.textfield.TextInputEditText
import com.zhiqiu.voice.BuildConfig
import com.zhiqiu.voice.R
import com.zhiqiu.voice.data.Conversation
import com.zhiqiu.voice.data.Msg
import com.zhiqiu.voice.data.ROLE_ASSISTANT
import com.zhiqiu.voice.data.ROLE_USER
import com.zhiqiu.voice.domain.overrides.OverrideMenu
import com.zhiqiu.voice.domain.overrides.ParamSpec
import com.zhiqiu.voice.domain.overrides.ProviderMeta
import com.zhiqiu.voice.domain.overrides.SlotMenu
import com.zhiqiu.voice.feature.chat.ChatAdapter
import com.zhiqiu.voice.feature.sessions.SessionAdapter
import com.zhiqiu.voice.feature.settings.SlotPanel
import com.zhiqiu.voice.shared.status.Page
import com.zhiqiu.voice.shared.status.pagePlan
import java.text.SimpleDateFormat
import java.util.Locale

/**
 * 截图用例共用的屏幕参数与「最小假数据」装配。
 *
 * 只读：直接 inflate 生产布局、直接 new 生产 `SlotPanel` / `ChatAdapter` / `SessionAdapter`，
 * 切页可见性直接用生产的 `pagePlan()`，保证图里的字号/间距/配色/显隐与真机同源。
 * **不修改任何生产代码。**
 */
object ScreenshotFixtures {

    /**
     * 1080px @480dpi = **360dp 宽**（density 3x），2400px = 800dp 高。
     * `softButtons = false` 去掉导航栏；系统 UI 由 `showSystemUi = false` 关掉。
     */
    val baseConfig = DeviceConfig.PIXEL_5.copy(
        screenWidth = 1080,
        screenHeight = 2400,
        xdpi = 480,
        ydpi = 480,
        density = Density.XXHIGH,
        softButtons = false,
        nightMode = NightMode.NOTNIGHT,
    )

    // ------------------------------------------------------------ 设置页

    /**
     * 设置页（2026-11-07 排序定稿：连接 → 麦克风 → 大脑 → 听 → 读 → 高级 → 配置信息 → 崩溃）。
     *
     * @param advanced true = 展开「高级设置」（三个输入框 + 等待提示音可见）：称呼留空看 hint 原位，
     *   地址 / token 填值看 hint 上浮后的版面与 helper 行。
     *
     * 运行期计数项（版本）在这里补上，否则那行是空白——不是布局问题。
     */
    fun inflateSettings(inflater: LayoutInflater, advanced: Boolean = false): View {
        val root = inflater.inflate(R.layout.page_settings, null, false)
        val ctx = root.context

        // 运行期由 SettingsBinder 写入（build.gradle 已开 buildConfig）
        root.findViewById<TextView>(R.id.tvAppVersion).text = ctx.getString(
            R.string.set_app_version, BuildConfig.VERSION_NAME, BuildConfig.VERSION_CODE
        )

        // 开关保留「开/关」两种状态各一处，方便审 OFF/ON 两种轨道的对比色
        root.findViewById<MaterialSwitch>(R.id.swAutoConnect).isChecked = true
        root.findViewById<MaterialSwitch>(R.id.swTone).isChecked = true

        // 两个状态点默认是白圆（颜色由代码 backgroundTint 给）：按生产口径补上，
        // 否则浅色卡片上一个白点会被误读成「灯没了」。
        // 连接=离线红（connPhaseColorRes(OFFLINE) = state_err）；麦克风=无占用灰（MicTone.NONE = colorOutline）
        root.findViewById<View>(R.id.vConnDot).backgroundTintList =
            ColorStateList.valueOf(ctx.getColor(R.color.state_err))
        root.findViewById<View>(R.id.vMicDot).backgroundTintList = ColorStateList.valueOf(
            MaterialColors.getColor(root, com.google.android.material.R.attr.colorOutline)
        )

        fillSlots(root, demoMenu())

        if (advanced) {
            // 生产（SettingsBinder.setup）按上次状态恢复；展开 = swAdvanced 打开 + 内容 VISIBLE
            root.findViewById<MaterialSwitch>(R.id.swAdvanced).isChecked = true
            root.findViewById<View>(R.id.llAdvanced).visibility = View.VISIBLE
            // 称呼留空（看 hint 原位），另外两个填值（看 hint 上浮 + helper 行）
            root.findViewById<TextInputEditText>(R.id.edtHostOverride).setText("192.0.2.10:8765")
            root.findViewById<TextInputEditText>(R.id.edtTokenOverride).setText("zq_demo_token")
        }
        return root
    }

    /**
     * 三槽是运行时 inflate 的：用生产 `SlotPanel` 分别铺进 `llSlotLlm` / `llSlotAsr` / `llSlotTts`，
     * 与 `SettingsBinder.setupSlots()` 同一口径（卡标题在 page_settings.xml，块内不再有标题行）。
     */
    private fun fillSlots(root: View, menu: OverrideMenu) {
        val ctx = root.context
        val containers = mapOf(
            "llm" to R.id.llSlotLlm,
            "asr" to R.id.llSlotAsr,
            "tts" to R.id.llSlotTts,
        )
        containers.forEach { (slot, containerId) ->
            val slotMenu = menu.slot(slot)
            if (slotMenu.options.isEmpty()) return@forEach
            root.findViewById<LinearLayout>(containerId).addView(
                SlotPanel(
                    ctx = ctx,
                    slot = slot,
                    menu = slotMenu,
                    currentProvider = slotMenu.default,
                    currentParams = emptyMap(),
                    listener = object : SlotPanel.Listener {
                        override fun onProvider(slot: String, provider: String) = Unit
                        override fun onParam(slot: String, key: String, value: String) = Unit
                    },
                ).create()
            )
        }
    }

    // ------------------------------------------------------------ 对话页

    /**
     * 外壳（toolbar + 对话页 + 底部页签），只留对话页可见。
     *
     * @param filled true = 输入框已有一句中文（发送键出现）；false = 空输入（发送键收起）
     * @param inCall true = 标题栏通话键切到通话中（红圈 + 白色挂断），用来核对「两态圈径/字形一样大」
     */
    fun inflateChat(
        inflater: LayoutInflater,
        filled: Boolean = true,
        inCall: Boolean = false,
        messages: List<Msg> = demoMessages(),
        now: (() -> Long)? = null,
    ): View {
        val root = inflater.inflate(R.layout.activity_main, null, false)
        val ctx = root.context
        applyPagePlan(root, Page.CHAT)

        // 标题：真机走 MainActivity.applyTitle(UiCommand.Title) —— 通话态文案 + 连接相位色小点。
        // 在线待机 = 「● 知秋」（title_chat），不是「● 待机」：待机只在下面状态条出现一次。
        root.findViewById<MaterialToolbar>(R.id.toolbar).title =
            SpannableString("● ${ctx.getString(R.string.title_chat)}").apply {
                setSpan(
                    ForegroundColorSpan(ctx.getColor(R.color.state_ok)),
                    0, 1, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE
                )
                setSpan(RelativeSizeSpan(0.72f), 0, 1, Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            }
        root.findViewById<TextView>(R.id.tvStatusState).text = ctx.getString(R.string.state_idle)

        // 有消息 → 空态欢迎语收起
        root.findViewById<View>(R.id.llEmpty).visibility = View.GONE
        val rv = root.findViewById<RecyclerView>(R.id.rvChat)
        rv.layoutManager = LinearLayoutManager(ctx)
        rv.adapter = if (now == null) {
            ChatAdapter(messages.toMutableList())
        } else {
            ChatAdapter(messages.toMutableList(), now)
        }

        val input = root.findViewById<TextInputEditText>(R.id.edtInput)
        if (filled) input.setText("谢谢，就这样")
        // 生产（ChatBinder.inputWatcher）：非空白才显示发送键，空输入整颗收起
        root.findViewById<FloatingActionButton>(R.id.btnSend).visibility =
            if (input.text.isNullOrBlank()) View.GONE else View.VISIBLE

        // 通话中：红圈 + 白色挂断（与 renderCallKey 的 IN_CALL 分支同一套资源）
        if (inCall) {
            val glyph = root.findViewById<ImageView>(R.id.icCallGlyph)
            glyph.setImageResource(R.drawable.ic_call_hangup_32)
            glyph.imageTintList = ColorStateList.valueOf(
                MaterialColors.getColor(glyph, com.google.android.material.R.attr.colorOnError)
            )
            val circle = root.findViewById<View>(R.id.vCallCircle)
            circle.visibility = View.VISIBLE
            circle.setBackgroundResource(R.drawable.bg_call_hangup)
        }
        return root
    }

    // ------------------------------------------------------------ 会话列表页

    /** 外壳 + 会话页（列表 + 右下角「新建会话」FAB）。 */
    fun inflateSessions(inflater: LayoutInflater): View {
        val root = inflater.inflate(R.layout.activity_main, null, false)
        val ctx = root.context
        applyPagePlan(root, Page.SESSIONS)

        root.findViewById<View>(R.id.tvSessionsEmpty).visibility = View.GONE
        val rv = root.findViewById<RecyclerView>(R.id.rvSessions)
        rv.layoutManager = LinearLayoutManager(ctx)
        rv.adapter = SessionAdapter(
            items = demoSessions(),
            activeId = demoSessions().first().id,
            onClick = {},
            onDelete = {},
        )
        return root
    }

    /** 切页可见性/标题/工具栏动作一律走生产的 `pagePlan()`，不在测试里另写一套。 */
    private fun applyPagePlan(root: View, page: Int) {
        val ctx = root.context
        val plan = pagePlan(page)
        root.findViewById<View>(R.id.pageChat).visibility =
            if (page == Page.CHAT) View.VISIBLE else View.GONE
        root.findViewById<View>(R.id.pageSessions).visibility =
            if (page == Page.SESSIONS) View.VISIBLE else View.GONE
        root.findViewById<View>(R.id.pageLogs).visibility =
            if (page == Page.LOGS) View.VISIBLE else View.GONE
        root.findViewById<View>(R.id.pageSettings).visibility =
            if (page == Page.SETTINGS) View.VISIBLE else View.GONE
        root.findViewById<View>(R.id.llStatusStrip).visibility =
            if (plan.statusStripVisible) View.VISIBLE else View.GONE
        val toolbar = root.findViewById<MaterialToolbar>(R.id.toolbar)
        toolbar.menu.findItem(R.id.action_new_chat)?.isVisible = plan.newChatVisible
        toolbar.menu.findItem(R.id.action_call)?.isVisible = plan.newChatVisible
        if (plan.titleRes != 0) toolbar.title = ctx.getString(plan.titleRes)
        root.findViewById<BottomNavigationView>(R.id.navBar).selectedItemId = when (page) {
            Page.SESSIONS -> R.id.nav_sessions
            Page.LOGS -> R.id.nav_logs
            Page.SETTINGS -> R.id.nav_settings
            else -> R.id.nav_chat
        }
    }

    // ------------------------------------------------------------ 假数据

    private fun demoMessages(): List<Msg> = listOf(
        Msg(ROLE_USER, "帮我把明天上午的会改到下午三点"),
        Msg(ROLE_ASSISTANT, "好的，明天上午的会已挪到 15:00，我提前 10 分钟叫你。"),
        Msg(ROLE_USER, "顺便提醒我带充电器"),
    )

    /** 时间分隔用例：首条显示、相邻 20 秒不显示、间隔 7 分钟再显示。 */
    fun timeDividerMessages(now: Long): List<Msg> = listOf(
        Msg(ROLE_USER, "帮我把明天上午的会改到下午三点", ts = now - 10 * 60_000),
        Msg(
            ROLE_ASSISTANT,
            "好的，明天上午的会已挪到 15:00，我提前 10 分钟叫你。",
            ts = now - 10 * 60_000 + 20_000
        ),
        Msg(ROLE_USER, "顺便提醒我带充电器", ts = now - 3 * 60_000),
    )

    private fun ts(text: String): Long =
        SimpleDateFormat("yyyy-MM-dd HH:mm", Locale.CHINA).parse(text)!!.time

    private fun demoSessions(): List<Conversation> = listOf(
        Conversation(
            id = "s1",
            title = "帮我把明天上午的会改到下午三点",
            createdAt = ts("2026-11-07 09:12"),
            updatedAt = ts("2026-11-07 09:41"),
            messages = mutableListOf(Msg(ROLE_ASSISTANT, "好的，明天上午的会已挪到 15:00，我提前 10 分钟叫你。")),
        ),
        Conversation(
            id = "s2",
            title = "周末去杭州两天怎么安排",
            createdAt = ts("2026-11-06 21:05"),
            updatedAt = ts("2026-11-06 21:40"),
            messages = mutableListOf(Msg(ROLE_ASSISTANT, "周六上午到西湖边走走，下午去灵隐；周日留给河坊街和回程。")),
        ),
        Conversation(
            id = "s3",
            title = "把这段周报改得更像人写的",
            createdAt = ts("2026-11-05 18:20"),
            updatedAt = ts("2026-11-05 18:33"),
            messages = mutableListOf(Msg(ROLE_USER, "把这段周报改得更像人写的")),
        ),
        Conversation(
            id = "s4",
            title = "明天天气",
            createdAt = ts("2026-11-04 22:10"),
            updatedAt = ts("2026-11-04 22:11"),
            messages = mutableListOf(Msg(ROLE_ASSISTANT, "明天多云转晴，12~21℃，早晚有风。")),
        ),
    )

    /**
     * 与本仓 `config.yaml`（2026-11-07 主树）逐字对齐的菜单假数据：label / desc / tier 一致。
     * 真机上这份来自服务端 `build_override_menu`，所以文案长度直接影响卡片高度与折行，
     * 不要在这里自造更长的描述。
     */
    fun demoMenu(): OverrideMenu = OverrideMenu(
        slots = mapOf(
            "llm" to SlotMenu(
                default = "gateway",
                options = listOf("gateway", "ark"),
                params = mapOf(
                    "gateway" to emptyList(),
                    "ark" to listOf(
                        ParamSpec(
                            key = "history_turns",
                            label = "记住最近多少条消息",
                            kind = "enum",
                            options = listOf("4", "10", "20"),
                            default = "20",
                        )
                    ),
                ),
                meta = mapOf(
                    "gateway" to ProviderMeta(
                        label = "Gateway 知秋",
                        desc = "有长期记忆，首字约 20–30 秒，不花外部额度。",
                        tier = "local",
                        tierLabel = "自建",
                    ),
                    "ark" to ProviderMeta(
                        label = "火山豆包",
                        desc = "响应最快，有记忆，按套餐额度计费。",
                        tier = "paid",
                        tierLabel = "套餐",
                    ),
                ),
            ),
            "asr" to SlotMenu(
                default = "volc-plan-asr",
                options = listOf("volc-plan-asr", "faster-whisper", "sensevoice"),
                meta = mapOf(
                    "volc-plan-asr" to ProviderMeta(
                        label = "火山流式识别",
                        desc = "边说边出字，标点最准，按套餐计费。",
                        tier = "paid",
                        tierLabel = "套餐",
                    ),
                    "faster-whisper" to ProviderMeta(
                        label = "Whisper",
                        desc = "自建服务，准确优先，离线不联网，出字偏慢。",
                        tier = "local",
                        tierLabel = "自建",
                    ),
                    "sensevoice" to ProviderMeta(
                        label = "SenseVoice",
                        desc = "自建服务，出字最快，离线不联网。",
                        tier = "local",
                        tierLabel = "自建",
                    ),
                ),
            ),
            "tts" to SlotMenu(
                // 2026-11-14 对齐服务端实况（排序文档 #21）：默认 = edge-direct（免费档），
                // 菜单 = edge-direct / volc-plan-tts / mimo_tts；voice-alt 已 enabled:false 不再下发。
                default = "edge-direct",
                options = listOf("edge-direct", "volc-plan-tts", "mimo_tts"),
                params = mapOf(
                    "volc-plan-tts" to listOf(
                        ParamSpec(
                            key = "speaker",
                            label = "音色",
                            kind = "enum",
                            options = listOf("kefu", "vv", "xiaohe", "teacher"),
                            default = "kefu",
                            labels = mapOf(
                                "kefu" to "客服女声 · 默认",
                                "vv" to "VV 女声",
                                "xiaohe" to "小何女声",
                                "teacher" to "英语教学女声",
                            ),
                        )
                    ),
                    "edge-direct" to listOf(
                        ParamSpec(
                            key = "speaker",
                            label = "音色",
                            kind = "enum",
                            options = listOf(
                                "zh-CN-XiaoxiaoNeural",
                                "zh-CN-YunxiNeural",
                                "zh-CN-YunyangNeural",
                                "zh-CN-XiaoyiNeural",
                            ),
                            default = "zh-CN-XiaoxiaoNeural",
                            labels = mapOf(
                                "zh-CN-XiaoxiaoNeural" to "晓晓 · 女声（默认）",
                                "zh-CN-YunxiNeural" to "云希 · 男声",
                                "zh-CN-YunyangNeural" to "云扬 · 男声 · 新闻",
                                "zh-CN-XiaoyiNeural" to "晓伊 · 女声 · 活泼",
                            ),
                        )
                    ),
                    "mimo_tts" to listOf(
                        ParamSpec(
                            key = "speaker",
                            label = "音色",
                            kind = "enum",
                            options = listOf(
                                "mimo_default", "冰糖", "茉莉", "苏打", "白桦",
                                "Mia", "Chloe", "Milo", "Dean",
                            ),
                            default = "mimo_default",
                        )
                    ),
                ),
                meta = mapOf(
                    "volc-plan-tts" to ProviderMeta(
                        label = "火山 seed-tts",
                        desc = "边合成边播，首音快，音色最自然，按套餐计费。",
                        tier = "paid",
                        tierLabel = "套餐",
                    ),
                    "edge-direct" to ProviderMeta(
                        label = "Edge 晓晓",
                        desc = "免费，首音较快，可选多个音色，断网不可用。",
                        tier = "free",
                        tierLabel = "免费",
                    ),
                    "mimo_tts" to ProviderMeta(
                        label = "小米 MiMo",
                        desc = "不推荐，首音慢，偶尔无声。",
                    ),
                ),
            ),
        ),
        barge = listOf("keyword", "energy", "off"),
        bargeLabels = mapOf("keyword" to "关键字", "energy" to "任何声音", "off" to "关"),
    )
}
