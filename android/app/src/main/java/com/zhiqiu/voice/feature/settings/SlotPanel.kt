package com.zhiqiu.voice.feature.settings

import android.content.Context
import android.view.LayoutInflater
import android.view.View
import android.widget.AdapterView
import android.widget.ArrayAdapter
import android.widget.LinearLayout
import android.widget.TextView
import com.google.android.material.materialswitch.MaterialSwitch
import com.google.android.material.textfield.MaterialAutoCompleteTextView
import com.zhiqiu.voice.R
import com.zhiqiu.voice.common.listener.ListenerScope
import com.zhiqiu.voice.data.Prefs
import com.zhiqiu.voice.domain.overrides.ParamSpec
import com.zhiqiu.voice.domain.overrides.SingleChoice
import com.zhiqiu.voice.domain.overrides.SlotMenu

/**
 * 单个槽卡的内容块（不是弹窗、没有槽内标题行）：引擎下拉 → 音色（声明才出现）→ 参数（声明才出现）→ 灰色 desc。
 *
 * 纪律：
 * - **不认识任何 provider 名字**：显示名、描述、参数全部来自服务端菜单；
 *   客户端只按 [ParamSpec.kind] 渲染（enum → 下拉，bool → 开关）。
 * - **必须是真下拉框**：`TextInputLayout + MaterialAutoCompleteTextView`，界面上只留当前值一行；
 *   不许退回 RadioGroup / 一排单选圆点，也不许按 tier 拆组。
 * - **provider 选中态唯一**（[SingleChoice]）；参数改值时只就地更新那一行，
 *   换 provider 由宿主只重建**本槽卡**（绝不重建整页）。
 * - 「听」槽固定一行打断说明（说关键词可打断），**没有档位下拉**。
 * - 服务端下发 `options: []` 是合法的（固定单一实现）：块照常出现，下拉禁用并换成一句说明。
 * - 灰色 desc 跟着选中项走；服务端没给描述就整行不显示（不编文案）。
 * - 参数区「有没有」由该 provider 自己的声明决定：没声明就整块不渲染（不做灰控件占位）。
 * - 换引擎 → 清掉该槽参数（音色取新引擎第一项），由宿主落盘并自动重连生效。
 */
class SlotPanel(
    private val ctx: Context,
    private val slot: String,
    private val menu: SlotMenu,
    currentProvider: String,
    currentParams: Map<String, String>,
    private val listener: Listener,
) {
    interface Listener {
        fun onProvider(slot: String, provider: String)
        fun onParam(slot: String, key: String, value: String)
    }

    private lateinit var ddProvider: MaterialAutoCompleteTextView
    private lateinit var llVoice: LinearLayout
    private lateinit var llParams: LinearLayout
    private lateinit var tvDesc: TextView
    private lateinit var root: View
    /** 已铺出来的参数控件：改值时就地更新，不重建整片槽区（2026-11-07 真机反馈：标签重播动画）。 */
    private val enumDds = mutableMapOf<String, MaterialAutoCompleteTextView>()
    private val boolSwitches = mutableMapOf<String, MaterialSwitch>()
    private var bargeHint: TextView? = null
    /** 块内所有监听器走同一个 scope；重建/销毁时整体失效（不拖住宿主）。 */
    private val scope = ListenerScope()
    /** 引擎选中态的唯一来源：服务端默认项与本地已选项不同时，也只有一份。 */
    private val choice = SingleChoice(menu.options, current = currentProvider, default = menu.default)
    /** 块内的临时选择（落盘由监听者做，这里只负责重建时显示一致）。 */
    private val picked = LinkedHashMap<String, String>(currentParams)

    /** 选中项；`options` 为空（服务端固定单一实现）时回落到服务端默认项。 */
    private val provider: String get() = choice.selected.ifBlank { menu.default }

    /** 这个块属于哪个槽（llm / asr / tts）：增量更新按它找块。 */
    val slotId: String get() = slot

    /** 已经 addView 到槽容器的那个视图：换 provider 时就地替换它，不重排整片槽区。 */
    val createdView: View get() = root

    /** 直接铺进设置页的块；返回的 View 由宿主 addView 到槽容器里。 */
    fun create(): View {
        val view = LayoutInflater.from(ctx).inflate(R.layout.block_slot, null, false)
        root = view
        // root == null 时 inflate 不生成 LayoutParams，XML 根节点上的 layout_* 会被丢弃；
        // 这里显式给一份，宽度才真是 match_parent（不是 addView 时兜底的 wrap_content）。
        view.layoutParams = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.WRAP_CONTENT,
        )
        ddProvider = view.findViewById(R.id.ddProvider)
        llVoice = view.findViewById(R.id.llVoice)
        llParams = view.findViewById(R.id.llParams)
        tvDesc = view.findViewById(R.id.tvProviderDesc)

        renderProviderDropdown()
        renderParams()
        renderSelection()
        return view
    }

    fun detach() {
        scope.detach()
    }

    // ------------------------------------------------------------ 引擎下拉

    private fun renderProviderDropdown() {
        if (menu.options.isEmpty()) {
            // 已下发但无选项 = 服务端固定单一实现：块不消失，下拉禁用并说明当前是谁
            ddProvider.isEnabled = false
            ddProvider.setText(noteText(), false)
            return
        }
        bindDropdown(
            dd = ddProvider,
            items = menu.options.map { menu.optionText(it) },
            current = menu.optionText(provider),
        ) { index ->
            choose(menu.options[index])
        }
    }

    private fun choose(name: String) {
        if (!choice.select(name)) return
        picked.clear()
        listener.onProvider(slot, name)
    }

    // ------------------------------------------------------------ 参数区

    private fun renderParams() {
        llVoice.removeAllViews()
        llParams.removeAllViews()
        val specs = menu.paramsFor(provider)

        // 音色单列：只在「读」槽、且当前引擎自己声明了 speaker 时出现
        val voice = specs.firstOrNull { it.key == SPEAKER }
        if (slot == "tts" && voice != null) llVoice.addView(enumControl(voice))

        specs.filter { it.key != SPEAKER }.forEach { spec ->
            llParams.addView(if (spec.kind == "bool") boolControl(spec) else enumControl(spec))
        }

        // 打断说明归「听」：固定一句说明（不再让用户选档位），排在参数之后、描述之前
        if (slot == "asr") llParams.addView(bargeHintView())
    }

    /** 枚举参数 = 一个下拉框，选项文案用服务端 labels。 */
    private fun enumControl(spec: ParamSpec): View {
        val current = SingleChoice(
            spec.options,
            current = picked[spec.key].orEmpty(),
            default = spec.effectiveDefault,
        )
        val view = dropdownField(
            hint = spec.label,
            items = spec.options.map { spec.labelFor(it) },
            current = spec.labelFor(current.selected),
        ) { index ->
            val value = spec.options[index]
            picked[spec.key] = value
            listener.onParam(slot, spec.key, value)
        }
        // 记下控件本身：之后改值只就地 setText，不重建块（重建会让浮动标签重播一次动画）
        enumDds[spec.key] = view.findViewById(R.id.ddField)
        return view
    }

    /**
     * 打断说明：**固定一句**，不给下拉（2026-11-08 主人拍板）。
     * 服务端固定按「自动」档运行：直接说下一句会接管，说关键词也能打断；
     * 让用户选档位反而会出现「以为是出声即打断、实际只认关键词」的卡死体验。
     */
    private fun bargeHintView(): View {
        bargeHint = TextView(ctx).apply {
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT,
            ).apply { topMargin = dp(FIELD_GAP_DP) }
            androidx.core.widget.TextViewCompat.setTextAppearance(
                this,
                com.google.android.material.R.style.TextAppearance_Material3_BodySmall,
            )
            setTextColor(
                com.google.android.material.color.MaterialColors.getColor(
                    this,
                    com.google.android.material.R.attr.colorOnSurfaceVariant,
                )
            )
            alpha = 0.8f
        }
        renderBargeHint()
        return bargeHint!!
    }

    /**
     * 说明文案跟着服务端下发的关键词走：拿到过就列出来，没拿到就用通用句（不摆空列表）。
     * 关键词表来自服务端 ready（落盘缓存）。
     */
    fun renderBargeHint() {
        val tv = bargeHint ?: return
        val keywords = Prefs.bargeKeywords(ctx)
        tv.text = if (keywords.isEmpty()) ctx.getString(R.string.set_barge_hint_keyword_any)
        else ctx.getString(R.string.set_barge_hint_keyword, keywords.joinToString(" / "))
    }

    /** 改的是某个参数的值（结构没变）：就地更新控件文本，不重建块。 */
    fun applyParam(key: String, value: String) {
        picked[key] = value
        enumDds[key]?.let { dd ->
            val spec = menu.paramsFor(provider).firstOrNull { it.key == key } ?: return@let
            dd.setText(spec.labelFor(value), false)
        }
        boolSwitches[key]?.let { sw ->
            val on = value == "true" || value == "1"
            if (sw.isChecked != on) sw.isChecked = on
        }
    }

    /** 布尔参数 = 开关（服务端声明 kind=bool 才有）。 */
    private fun boolControl(spec: ParamSpec): View {
        val current = picked[spec.key].orEmpty().ifBlank { spec.effectiveDefault }
        return MaterialSwitch(ctx).apply {
            text = spec.label
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT,
            ).apply { topMargin = dp(8) }
            isChecked = current == "true" || current == "1"
            setOnCheckedChangeListener(scope.guard { _: android.widget.CompoundButton, on: Boolean ->
                val value = if (on) "true" else "false"
                picked[spec.key] = value
                listener.onParam(slot, spec.key, value)
            })
            boolSwitches[spec.key] = this
        }
    }

    // ------------------------------------------------------------ 描述 / 说明

    private fun renderSelection() {
        // 下拉下面那行灰色小字 = desc；按标点断成短句，一句一行，最多 4 行（2026-11-07 主人拍板）
        val helper = menu.helperText(provider)
        tvDesc.visibility = if (helper.isBlank()) View.GONE else View.VISIBLE
        tvDesc.text = formatDesc(helper)
    }

    /** 把一整段 desc 按标点切成短句：一句一行，超出 [MAX_DESC_LINES] 行用省略号收尾。 */
    private fun formatDesc(raw: String): String {
        val clauses = raw.split('，', '；', '。', ';', ',', '\n')
            .map { it.trim() }
            .filter { it.isNotEmpty() }
        if (clauses.isEmpty()) return ""
        val text = clauses.take(MAX_DESC_LINES).joinToString("\n")
        return if (clauses.size > MAX_DESC_LINES) "$text…" else text
    }

    /** `options: []` 时的说明文案：服务端固定用某个实现，客户端没有可选项。 */
    private fun noteText(): String {
        val label = menu.labelFor(menu.default)
        return if (label.isBlank()) ctx.getString(R.string.slot_no_options)
        else ctx.getString(R.string.slot_fixed_note, label)
    }

    // ------------------------------------------------------------ 下拉装配

    /** 一个独立的下拉字段（TextInputLayout 包 MaterialAutoCompleteTextView）。 */
    private fun dropdownField(
        hint: String,
        items: List<String>,
        current: String,
        onPick: (Int) -> Unit,
    ): View {
        val view = LayoutInflater.from(ctx).inflate(R.layout.field_dropdown, null, false)
        // 同 create()：root == null 不会生成 LayoutParams，XML 里的 margin 会被静默丢掉。
        // 间距在这里给（单一来源），否则音色/参数下拉会贴住上一个控件。
        view.layoutParams = LinearLayout.LayoutParams(
            LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.WRAP_CONTENT,
        ).apply { topMargin = dp(FIELD_GAP_DP) }
        val til = view.findViewById<com.google.android.material.textfield.TextInputLayout>(R.id.tilField)
        val dd = view.findViewById<MaterialAutoCompleteTextView>(R.id.ddField)
        til.hint = hint
        bindDropdown(dd, items, current, onPick)
        return view
    }

    /** 绑定适配器与点击回调；点一下展开、选完收起、界面只显示当前值。 */
    private fun bindDropdown(
        dd: MaterialAutoCompleteTextView,
        items: List<String>,
        current: String,
        onPick: (Int) -> Unit,
    ) {
        dd.setAdapter(ArrayAdapter(ctx, R.layout.item_dropdown, items))
        dd.setText(current, false)
        dd.setOnClickListener(scope.guard { _: View -> dd.showDropDown() })
        dd.setOnItemClickListener(itemClick { position -> onPick(position) })
        scope.onDetach { dd.setOnItemClickListener(null) }
    }

    /** AdapterView 的四参回调：`guard` 只覆盖 0–2 参，这里自带 alive 判断。 */
    private fun itemClick(block: (Int) -> Unit): AdapterView.OnItemClickListener =
        AdapterView.OnItemClickListener { _, _, position, _ ->
            if (scope.alive) block(position)
        }

    private fun dp(value: Int): Int = (value * ctx.resources.displayMetrics.density).toInt()

    private companion object {
        /** 服务端约定的音色参数键（menu 契约里就是 `speaker`，不是 provider 名字）。 */
        const val SPEAKER = "speaker"
        /** 参数下拉与上一个控件之间的间距（XML 里写会被 root==null 的 inflate 丢掉）；4 的倍数。 */
        const val FIELD_GAP_DP = 8
        /** 灰色 desc 最多显示几行（超出截断，避免长文案把卡片撑高）。 */
        const val MAX_DESC_LINES = 4
    }
}
