package com.zhiqiu.voice.feature.settings

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.view.View
import android.widget.AdapterView
import android.widget.ArrayAdapter
import android.widget.CompoundButton
import android.widget.LinearLayout
import android.widget.TextView
import com.google.android.material.color.MaterialColors
import com.google.android.material.materialswitch.MaterialSwitch
import com.google.android.material.textfield.MaterialAutoCompleteTextView
import com.zhiqiu.voice.BuildConfig
import com.zhiqiu.voice.R
import com.zhiqiu.voice.audio.AudioChannel
import com.zhiqiu.voice.common.listener.ListenerScope
import com.zhiqiu.voice.common.listener.PageBinder
import com.zhiqiu.voice.data.Prefs
import com.zhiqiu.voice.databinding.PageSettingsBinding
import com.zhiqiu.voice.domain.overrides.OverrideMenu
import com.zhiqiu.voice.shared.diagnostics.CrashLog
import com.zhiqiu.voice.shared.status.ConnTone
import com.zhiqiu.voice.shared.status.UiCommand

/**
 * 设置页一眼需要的连接快照：把「菜单 / 是否在线 / 连接卡指令 / 断开可用性」
 * 收成一个值，Binder 一次取完，宿主不必平铺多个 getter。
 */
data class SettingsConnSnapshot(
    val menu: OverrideMenu,
    val online: Boolean,
    val card: UiCommand.ConnCard?,
    val canStop: Boolean,
    val connecting: Boolean,
)

/** 连接类：重连/断开与状态展示。 */
interface SettingsConnectionHost {
    fun connSnapshot(): SettingsConnSnapshot
    fun connectNow(reason: String, wantMic: Boolean? = null)
    fun disconnect()
}

/** 通话类：麦克风面板。 */
interface SettingsCallHost {
    fun micOn(): Boolean
    fun requireRecordPermission(): Boolean
    fun setCalling(on: Boolean)
}

/** 保存类：配置写盘后的副作用（真的去应用、重握手、拉起更新）。 */
interface SettingsEffectsHost {
    fun applyServicePrefs()
    fun onNicknameSaved()
    fun onOverrideApplied(slot: String)
    fun checkUpdate()
    fun toast(msg: String)
}

/** 设置页需要宿主做的事，按页面职责拆成三组（不再是一个 16 方法的平铺接口）。 */
interface SettingsHost : SettingsConnectionHost, SettingsCallHost, SettingsEffectsHost

/**
 * 设置页装配：连接卡 / 麦克风卡 / 三槽卡 / 高级区 / 配置信息 / 崩溃卡。
 *
 * 顺序固定：连接 → 麦克风 → 大脑 → 听 → 读 → 高级 → 配置信息 → 崩溃（仅异常）。
 * 三槽（大脑 / 听 / 读）**各自一张独立 MaterialCardView**；卡内只有
 * 引擎下拉 → 音色/参数（声明才出现）→ 灰色 desc，没有槽内标题行。
 * 选项真源在服务端 ready 下发的菜单，**客户端不认识任何 provider 名字**。
 */
class SettingsBinder(
    views: PageSettingsBinding,
    host: SettingsHost,
) : PageBinder {
    private val scope = ListenerScope()
    private var views: PageSettingsBinding? = views
    private var host: SettingsHost? = host
    /** 代码回写 swMic 时的防抖标志：避免 setChecked → 监听器 → setCalling 的假触发。 */
    private var micSwitchSyncing = false
    /** 诊断原文：设置页不再显示，只随「复制配置」带出去。 */
    private var diagMeta: String = ""
    private var diagTiming: String = ""

    fun setup() {
        val b = views ?: return
        val ctx = b.root.context

        // 地址/token 全内置：明面只有状态灯 + 重连/断开
        b.btnReconnect.setOnClickListener(scope.guard { _: View -> host?.connectNow("手动重连") })
        b.btnDisconnect.setOnClickListener(scope.guard { _: View -> host?.disconnect() })
        renderConn()

        // 高级区：称呼（空会话欢迎语；留空 = 默认「朋友」）
        b.edtNickname.setText(Prefs.nicknameOverride(ctx))
        b.edtNickname.setOnEditorActionListener(editorGuard { saveNickname() })
        b.edtNickname.setOnFocusChangeListener(scope.guard { _: View, hasFocus: Boolean ->
            if (!hasFocus) saveNickname()
        })

        // 高级区：服务地址 / token 覆盖（留空 = 回内置）
        b.edtHostOverride.setText(Prefs.hostOverride(ctx))
        b.edtHostOverride.setOnEditorActionListener(editorGuard { saveHostOverride() })
        b.edtHostOverride.setOnFocusChangeListener(scope.guard { _: View, hasFocus: Boolean ->
            if (!hasFocus) saveHostOverride()
        })
        b.edtTokenOverride.setText(Prefs.tokenOverride(ctx))
        b.edtTokenOverride.setOnEditorActionListener(editorGuard { saveTokenOverride() })
        b.edtTokenOverride.setOnFocusChangeListener(scope.guard { _: View, hasFocus: Boolean ->
            if (!hasFocus) saveTokenOverride()
        })

        // 高级区：一个开关一开一关，展开状态落盘（下次进页保持上次状态）
        val advancedOpen = Prefs.advancedExpanded(ctx)
        b.llAdvanced.visibility = if (advancedOpen) View.VISIBLE else View.GONE
        b.swAdvanced.isChecked = advancedOpen
        b.swAdvanced.setOnCheckedChangeListener(scope.guard { _: CompoundButton, on: Boolean ->
            Prefs.setAdvancedExpanded(ctx, on)
            b.llAdvanced.visibility = if (on) View.VISIBLE else View.GONE
        })

        bindSwitch(b.swAutoConnect, Prefs.K_AUTO_CONNECT, Prefs.autoConnect(ctx))

        // 麦克风面板：开关 = 现在开不开麦；没连通时打开 → 先建链再开麦
        b.swMic.isChecked = host?.micOn() == true
        b.swMic.setOnCheckedChangeListener(scope.guard { _: CompoundButton, checked: Boolean ->
            val h = host ?: return@guard
            if (micSwitchSyncing) return@guard
            if (checked && !h.requireRecordPermission()) {
                setMicChecked(false)
                return@guard
            }
            if (checked && !h.connSnapshot().online) {
                h.connectNow("设置页开麦", wantMic = true)
                return@guard
            }
            h.setCalling(checked)
        })
        // 「自动连麦」只表示**下次连接**是否自动开麦（与 swAutoConnect 语义对齐）：
        // 关掉它不挂断当前通话、不动麦克风开关，落盘后由 applyServicePrefs 生效。
        bindSwitch(b.swAutoMic, Prefs.K_AUTO_MIC, Prefs.autoMic(ctx))
        bindSwitch(b.swTone, Prefs.K_TONE, Prefs.tone(ctx))
        bindSwitch(b.swLowLatency, Prefs.K_LOW_LATENCY, Prefs.lowLatency(ctx))
        bindSwitch(b.swBackgroundCall, Prefs.K_BACKGROUND_CALL, Prefs.backgroundCall(ctx))
        bindSwitch(b.swKeepScreen, Prefs.K_KEEP_SCREEN, Prefs.keepScreenOn(ctx))
        bindSwitch(b.swScreenOffCall, Prefs.K_SCREEN_OFF_CALL, Prefs.screenOffCall(ctx))

        bindAudioChannel()
        bindSwitch(b.swForceAec, Prefs.K_FORCE_AEC, Prefs.forceAec(ctx))

        // 先用上次缓存的菜单铺一遍：连不上时设置页也有入口可选（真源仍是服务端）
        setupSlots()
        renderBargeHint()
        diagMeta = ctx.getString(R.string.diag_none)
        b.tvAppVersion.text = ctx.getString(
            R.string.set_app_version, BuildConfig.VERSION_NAME, BuildConfig.VERSION_CODE
        )
        b.btnCheckUpdate.setOnClickListener(scope.guard { _: View -> host?.checkUpdate() })
        b.btnCopyConfig.setOnClickListener(scope.guard { _: View -> copyConfig() })
        setupCrashCard()
    }

    // ------------------------------------------------------------ 连接卡 / 按钮 / 麦克风面板

    /** 连接卡 + 重连/断开按钮：数据来自宿主快照，绘制归本 Binder。 */
    fun renderConn() {
        val snap = host?.connSnapshot() ?: return
        renderConnCard(snap.card)
        renderConnectionButtons(snap.canStop, snap.connecting)
    }

    /** 连接卡：灯色 + 状态文字；离线正文色、连接中中性色、在线用强调色（配色规则同改造前）。 */
    fun renderConnCard(c: UiCommand.ConnCard?) {
        val b = views ?: return
        if (c == null) return
        val dotColor = b.root.context.getColor(c.dotColorRes)
        b.tvConnState.text = b.root.context.getString(c.text)
        b.tvConnState.setTextColor(
            when (c.tone) {
                // 离线：正文色，别让「未连接」靠红字读（红只留给状态点）
                ConnTone.BODY -> MaterialColors.getColor(
                    b.tvConnState,
                    com.google.android.material.R.attr.colorOnSurface,
                )
                // 连接中：黄色文字在浅色底只有 2.3:1，看不清；改成中性正文色，用黄点表达进行中
                ConnTone.VARIANT -> MaterialColors.getColor(
                    b.tvConnState,
                    com.google.android.material.R.attr.colorOnSurfaceVariant,
                )
                ConnTone.ACCENT -> dotColor
            }
        )
        b.vConnDot.backgroundTintList = android.content.res.ColorStateList.valueOf(dotColor)
    }

    /** 重连/断开按钮可用性：重连任何时刻都可点；连接中时断开=停止重连（文案跟着换）。 */
    fun renderConnectionButtons(canStop: Boolean, connecting: Boolean) {
        val b = views ?: return
        val ctx = b.root.context
        b.btnReconnect.isEnabled = true
        b.btnDisconnect.isEnabled = canStop
        b.btnDisconnect.text = ctx.getString(
            if (connecting) R.string.stop_reconnect else R.string.btn_disconnect
        )
    }

    /** 把麦克风面板的开关跟 micOn 同步（不触发监听器）。 */
    fun setMicChecked(on: Boolean) {
        val b = views ?: return
        micSwitchSyncing = true
        b.swMic.isChecked = on
        micSwitchSyncing = false
    }

    /**
     * 「怎么说才能打断知秋」那行说明挂在打断方式下拉下面（SlotPanel 内），
     * 这里只负责在「切页 / 连上服务端拿到关键词」这些外部时机让它重算一次。
     */
    fun renderBargeHint() {
        panels.forEach { it.renderBargeHint() }
    }

    /** 诊断信息：界面上不再铺开，只留作「复制配置」的内容。 */
    fun renderDiagTiming(text: String) {
        diagTiming = text
    }

    fun renderDiagMeta(text: String) {
        diagMeta = text
    }

    // ------------------------------------------------------------ 三槽块

    /** 槽顺序固定：大脑 → 听 → 读。 */
    private val slotOrder = listOf("llm", "asr", "tts")

    /** 当前铺在页面里的块：重建前先解绑，避免监听器拖住旧视图。 */
    private val panels = mutableListOf<SlotPanel>()

    /** 上次真正铺出去的「菜单 + 本地选择」：回显时一致就不重建。 */
    private var renderedSig: String? = null

    private val slotListener = object : SlotPanel.Listener {
        override fun onProvider(slot: String, provider: String) {
            val c = views?.root?.context ?: return
            Prefs.setSlot(c, slot, provider)
            // 换引擎 → 音色/上下文轮数清空（取新引擎第一项，不记旧值）
            Prefs.clearSlotParams(c, slot)
            // 换引擎会改结构（参数项/音色项跟着 provider 走）：只重建**这一个槽的块**，
            // 另两个槽与页面其他卡一律不动（2026-11-07：原先整片 llSlots 重建会让标签重播动画）。
            rebuildSlot(slot)
            refreshSig(c)
            host?.onOverrideApplied(slot)
        }

        override fun onParam(slot: String, key: String, value: String) {
            val c = views?.root?.context ?: return
            Prefs.setParam(c, slot, key, value)
            // 只是值变了、结构没变：就地改那一行的文本，不重建任何块
            panels.firstOrNull { it.slotId == slot }?.applyParam(key, value)
            refreshSig(c)
            host?.onOverrideApplied(slot)
        }
    }

    /** 本地选择变了之后同步签名，免得随后的 ready 回显误判成「变了」又整片重建。 */
    private fun refreshSig(ctx: Context) {
        val h = host ?: return
        renderedSig = sigOf(h.connSnapshot().menu, ctx)
    }

    /** 槽区要重画的全部输入：菜单内容 + 每个槽的引擎/参数。 */
    private fun sigOf(menu: OverrideMenu, ctx: Context): String = buildString {
        append(menu.hashCode())
        slotOrder.forEach { slot ->
            append('|').append(Prefs.slot(ctx, slot))
            append('/').append(Prefs.params(ctx)[slot].orEmpty().toSortedMap())
        }
    }

    /**
     * 重画三个槽卡。
     *
     * - 三槽各自一张独立卡（`cvSlotLlm/Asr/Tts`），卡内只有 引擎下拉 → 音色/参数 → 灰色 desc；
     *   卡标题就是槽名，**不再有槽内标题行**。
     * - 老服务端（菜单不是三槽齐全）：**只显示它下发的槽卡**，其余卡收起，顶部一句话说明版本过旧；
     *   不探测、不置灰兜底、无第二套分支。
     * - 从未连上（菜单为空）：三张卡全部收起。
     */
    fun setupSlots() {
        val b = views ?: return
        val h = host ?: return
        val ctx = b.root.context
        val snap = h.connSnapshot()
        val menu = snap.menu
        val outdated = !menu.isEmpty && !menu.supportsSlots
        b.tvServerOutdated.visibility = if (outdated) View.VISIBLE else View.GONE

        panels.forEach { it.detach() }
        panels.clear()

        slotOrder.forEach { slot ->
            // 菜单为空（从未连上）/ 该槽未下发（老服务端）：整张卡收起，顶部提示行负责说明。
            // **options 为空但槽已下发**（固定单一实现，合法）要照常出卡，不能静默消失。
            val box = slotContainer(slot) ?: return@forEach
            box.removeAllViews()
            val present = !menu.isEmpty && menu.slots.containsKey(slot)
            slotCard(slot)?.visibility = if (present) View.VISIBLE else View.GONE
            if (!present) return@forEach
            val panel = buildPanel(ctx, slot, menu)
            panels += panel
            box.addView(panel.create())
        }
        renderedSig = sigOf(menu, ctx)
    }

    /**
     * 连接回显（ready）后同步槽区：菜单与本地选择都没变就**不重建**。
     *
     * 改一个覆盖项会触发重连，服务端回显的菜单与刚才一样；无脑 setupSlots() 会把
     * 三个槽连同全部输入框重新 inflate，浮动标签就重播一次动画（2026-11-07 真机反馈）。
     * 真变了（服务端改了菜单、或它把我选的值校正掉了）才全量重建。
     */
    fun syncSlotsIfChanged() {
        val b = views ?: return
        val h = host ?: return
        val ctx = b.root.context
        val menu = h.connSnapshot().menu
        val outdated = !menu.isEmpty && !menu.supportsSlots
        b.tvServerOutdated.visibility = if (outdated) View.VISIBLE else View.GONE
        if (sigOf(menu, ctx) == renderedSig) return
        setupSlots()
    }

    /** 按槽建一个块：`setupSlots` 全量铺与 `rebuildSlot` 单槽重建共用，口径不会漂。 */
    private fun buildPanel(ctx: Context, slot: String, menu: OverrideMenu): SlotPanel =
        SlotPanel(
            ctx = ctx,
            slot = slot,
            menu = menu.slot(slot),
            currentProvider = Prefs.slot(ctx, slot),
            currentParams = Prefs.params(ctx)[slot].orEmpty(),
            listener = slotListener,
        )

    /**
     * 只重建一个槽的块：清空**这一个槽卡内的容器**再铺新块。
     *
     * - 另两张槽卡、通话卡、高级区与崩溃卡一律不动（不会被重新 inflate，浮动标签不重播动画）；
     * - 槽没铺出来（菜单为空 / 老服务端没下发该槽）时回落到全量，行为与改造前一致。
     */
    private fun rebuildSlot(slot: String) {
        val h = host ?: return
        val box = slotContainer(slot) ?: return
        val idx = panels.indexOfFirst { it.slotId == slot }
        if (idx < 0) {
            setupSlots()
            return
        }
        val old = panels[idx]
        old.detach()
        val fresh = buildPanel(box.context, slot, h.connSnapshot().menu)
        panels[idx] = fresh
        box.removeAllViews()
        box.addView(fresh.create())
        slotCard(slot)?.visibility = View.VISIBLE
    }

    /** 槽 → 卡内容器（`block_slot` 铺在这里）。 */
    private fun slotContainer(slot: String): LinearLayout? = when (slot) {
        "llm" -> views?.llSlotLlm
        "asr" -> views?.llSlotAsr
        "tts" -> views?.llSlotTts
        else -> null
    }

    /** 槽 → 它自己的卡（槽未下发时整张卡收起）。 */
    private fun slotCard(slot: String): View? = when (slot) {
        "llm" -> views?.cvSlotLlm
        "asr" -> views?.cvSlotAsr
        "tts" -> views?.cvSlotTts
        else -> null
    }

    // ------------------------------------------------------------ 内部

    /** 建链前把「改完还没失焦」的地址/token/称呼落库（点重连不拿旧值去连）。 */
    fun commitConnectionInputs() {
        val b = views ?: return
        if (b.edtNickname.hasFocus()) saveNickname()
        if (b.edtHostOverride.hasFocus()) saveHostOverride()
        if (b.edtTokenOverride.hasFocus()) saveTokenOverride()
    }

    private fun saveNickname() {
        val b = views ?: return
        val ctx = b.root.context
        Prefs.get(ctx).edit()
            .putString(Prefs.K_NICKNAME, b.edtNickname.text.toString().trim())
            .apply()
        host?.onNicknameSaved()
    }

    private fun saveHostOverride() {
        val b = views ?: return
        Prefs.get(b.root.context).edit()
            .putString(Prefs.K_HOST, b.edtHostOverride.text.toString().trim())
            .apply()
    }

    private fun saveTokenOverride() {
        val b = views ?: return
        Prefs.get(b.root.context).edit()
            .putString(Prefs.K_TOKEN, b.edtTokenOverride.text.toString().trim())
            .apply()
    }

    /** 复制配置：版本 + 地址 + 打码 token + 诊断原文；界面上只露版本，其余只进剪贴板。 */
    private fun copyConfig() {
        val b = views ?: return
        val ctx = b.root.context
        val text = buildString {
            append(
                ctx.getString(
                    R.string.set_app_version, BuildConfig.VERSION_NAME, BuildConfig.VERSION_CODE
                )
            )
            append('\n').append("服务 ").append(Prefs.host(ctx))
            append('\n').append("Token ").append(maskToken(Prefs.token(ctx)))
            if (diagMeta.isNotBlank()) append('\n').append(diagMeta)
            if (diagTiming.isNotBlank()) append('\n').append(diagTiming)
        }
        val cm = ctx.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
        cm.setPrimaryClip(ClipData.newPlainText("config", text))
        host?.toast(ctx.getString(R.string.set_config_copied))
    }

    /** token 只露前 4 位：避免整串被误贴到群里。 */
    private fun maskToken(token: String): String =
        if (token.length <= 6) "****" else token.take(4) + "****"

    /** 音频通道路由：三档下拉。只放高级区，普通用户看不见。 */
    private fun bindAudioChannel() {
        val b = views ?: return
        val ctx = b.root.context
        val labels = listOf(
            ctx.getString(R.string.audio_channel_media),
            ctx.getString(R.string.audio_channel_comm),
            ctx.getString(R.string.audio_channel_comm_speaker),
        )
        val dd: MaterialAutoCompleteTextView = b.ddAudioChannel
        dd.setAdapter(ArrayAdapter(ctx, R.layout.item_dropdown, labels))
        dd.setText(labels[AudioChannel.fromKey(Prefs.audioChannel(ctx)).ordinal], false)
        dd.setOnClickListener(scope.guard { _: View -> dd.showDropDown() })
        dd.setOnItemClickListener(itemClick { position ->
            val channel = AudioChannel.entries.getOrNull(position) ?: return@itemClick
            Prefs.setAudioChannel(ctx, channel.key)
            dd.setText(labels[position], false)
            host?.applyServicePrefs()
        })
        scope.onDetach { dd.setOnItemClickListener(null) }
    }

    /** AdapterView 的四参回调：`guard` 只覆盖 0–2 参，这里自带 alive 判断。 */
    private fun itemClick(block: (Int) -> Unit): AdapterView.OnItemClickListener =
        AdapterView.OnItemClickListener { _, _, position, _ ->
            if (scope.alive) block(position)
        }

    private fun bindSwitch(sw: MaterialSwitch, key: String, current: Boolean) {
        sw.isChecked = current
        sw.setOnCheckedChangeListener(scope.guard { _: CompoundButton, checked: Boolean ->
            val c = views?.root?.context ?: return@guard
            Prefs.get(c).edit().putBoolean(key, checked).apply()
            host?.applyServicePrefs()
        })
    }

    private fun setupCrashCard() {
        val b = views ?: return
        val ctx = b.root.context
        val has = CrashLog.has(ctx)
        b.cvCrash.visibility = if (has) View.VISIBLE else View.GONE
        if (!has) return
        b.tvCrash.text = CrashLog.read(ctx)
        b.btnCopyCrash.setOnClickListener(scope.guard { _: View ->
            val cm = ctx.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
            cm.setPrimaryClip(ClipData.newPlainText("crash", b.tvCrash.text))
            host?.toast(ctx.getString(R.string.crash_copied))
        })
        b.btnClearCrash.setOnClickListener(scope.guard { _: View ->
            CrashLog.clear(ctx)
            b.cvCrash.visibility = View.GONE
        })
    }

    private fun editorGuard(block: () -> Unit) =
        TextView.OnEditorActionListener { _, _, _ ->
            if (scope.alive) block()
            false
        }

    override fun detach() {
        if (!scope.alive) return
        val b = views
        b?.btnReconnect?.setOnClickListener(null)
        b?.btnDisconnect?.setOnClickListener(null)
        b?.edtNickname?.setOnEditorActionListener(null)
        b?.edtNickname?.setOnFocusChangeListener(null)
        b?.edtHostOverride?.setOnEditorActionListener(null)
        b?.edtHostOverride?.setOnFocusChangeListener(null)
        b?.edtTokenOverride?.setOnEditorActionListener(null)
        b?.edtTokenOverride?.setOnFocusChangeListener(null)
        b?.swAdvanced?.setOnCheckedChangeListener(null)
        b?.btnCopyConfig?.setOnClickListener(null)
        b?.swAutoConnect?.setOnCheckedChangeListener(null)
        b?.swAutoMic?.setOnCheckedChangeListener(null)
        b?.swTone?.setOnCheckedChangeListener(null)
        b?.swLowLatency?.setOnCheckedChangeListener(null)
        b?.swBackgroundCall?.setOnCheckedChangeListener(null)
        b?.swKeepScreen?.setOnCheckedChangeListener(null)
        b?.swScreenOffCall?.setOnCheckedChangeListener(null)
        b?.ddAudioChannel?.setOnItemClickListener(null)
        b?.ddAudioChannel?.setOnClickListener(null)
        b?.swForceAec?.setOnCheckedChangeListener(null)
        b?.swMic?.setOnCheckedChangeListener(null)
        panels.forEach { it.detach() }
        panels.clear()
        b?.llSlotLlm?.removeAllViews()
        b?.llSlotAsr?.removeAllViews()
        b?.llSlotTts?.removeAllViews()
        b?.btnCheckUpdate?.setOnClickListener(null)
        b?.btnCopyCrash?.setOnClickListener(null)
        b?.btnClearCrash?.setOnClickListener(null)
        scope.detach()
        host = null
        views = null
    }
}
