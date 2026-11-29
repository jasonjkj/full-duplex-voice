package com.zhiqiu.voice.data

/**
 * 会话仓契约（S4 接口先行，2026-11-04；实现 = [ConversationStore]，零中间层）。
 *
 * 只描述**能力**：会话台账的增删改查 + 轮次历史的读写。签名里不出现
 * `SharedPreferences` / `File` 这类存储细节；持久化格式、落盘时机由实现自理
 * （现实现 = 单个 JSON 文件、每次改完立刻落盘）。
 *
 * 三条全局语义（各方法注释只写增量）：
 *  1. **不抛存储异常**：读失败 = 空台账，写失败 = 内存仍生效，对调用方静默。
 *  2. **未命中返回空/null，不兜底建会话**；唯一例外是 [active]（会开内存草稿）。
 *  3. **草稿态**：新建只活在内存，首条非空用户消息才入册（见 [append]）。
 *
 * 刻意不进本接口的两项（避免锁死错误抽象）：
 *  - `answerOwner`（回答归属）：轮次编排策略（originId ?: activeId），不是存储能力；
 *    后续随 Activity 拆分落到会话编排层，本仓不背这条规则。
 *  - `clearAll`：当前全仓无调用方，属于死能力；保留在实现类里，不写进契约。
 */
interface ConversationRepository {

    /** 会话保留上限；`<= 0` 表示不淘汰。改这个值只影响**后续**淘汰，不立即裁剪。 */
    var maxKeep: Int

    /**
     * 从持久层重建内存台账。
     * 输入：无。输出：无。
     * 失败语义：文件缺失/损坏 → 空台账，**不抛**。
     * 有损：会清掉当前内存草稿与所有未落盘的改动（重启语义）。
     */
    fun load()

    /** 已落库会话，最近更新在前。草稿**不在**其中（草稿只能经 [get]/[active] 取）。 */
    fun list(): List<Conversation>

    /**
     * 按 id 取会话，**包括内存草稿**。
     * 未命中 → `null`，不抛。
     * 注意：返回的是内存活对象，调用方改字段**不会**自动落盘。
     */
    fun get(id: String): Conversation?

    /**
     * 当前会话；没有就隐式开一条内存草稿（读操作带副作用），连续调用返回同一条。
     * 永不返回 null，永不抛。
     */
    fun active(): Conversation

    /**
     * 新建草稿并设为当前。
     * 输入：标题可空。输出：新会话（id 为 8 位 `[a-z0-9]`）。
     * 语义：不落盘、不占 [maxKeep]、不进 [list]；首条消息由 [append] 转正。
     */
    fun create(title: String = ""): Conversation

    /**
     * 删除会话。
     * 已落库 → 移除并落盘；删的是当前 → 切到剩余最近一条（一条不剩则留空，
     * **绝不**补空会话）；删的是草稿 → 只清内存。
     * 未知 id → 静默无操作（不抛）。
     */
    fun delete(id: String)

    /**
     * 切换当前会话。
     * 目标已落库 → 落盘，并**丢弃**当前草稿（没说出口的话不留痕）。
     * 目标是当前草稿 → 只切内存、不落盘。
     * 未知 id → 静默忽略：不抛、也不改当前会话。
     */
    fun setActive(id: String)

    /**
     * 追加一条消息并立即落盘。
     * 输入：`content` 为空白 → 静默丢弃（不建会话、不抛）；未知 id → 同样静默丢弃。
     * 输出：无。
     * 副作用：首条用户消息把草稿转正并定名（≤16 码点 + 「…」）；单会话超
     * [MAX_MESSAGES] 丢最旧；条数超 [maxKeep] 淘汰最旧（当前会话豁免）。
     */
    fun append(id: String, role: String, content: String, type: String = TYPE_TEXT)

    /**
     * 用服务端 transcript 回填最后一条**本地占位**的用户消息（文本 / 音频文件发送）。
     * 语义：最后一条不是用户消息、未知 id、空会话 → 静默不动（不抛）。
     * 现状差异：与 [append] 不同，这里**不校验空内容**（空白会把原消息覆盖成空）。
     */
    fun replaceLastUser(id: String, content: String, type: String = TYPE_TEXT)

    /**
     * 喂给 hello 的历史：只取 `type == text` 的消息，按时间序取最近 [turns] 条。
     * 输出：`(role, content)` 列表。未知 id / `turns <= 0` → 空列表，不抛。
     */
    fun historyFor(id: String, turns: Int): List<Pair<String, String>>
}
