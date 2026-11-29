"""打断裁决域（大文件立项书阶段 1，2026-11-06 自 session.py 拆出）。

领域（一句话）：**这句用户话是否构成对本轮回答的打断，以及打断后该保留哪段文本。**

- 拥有状态：回声基准（最近两句真正下发过音频的 AI 文本）＋本句关键词消费记录（hits）。
- 边界：输入 = 规范化文本 + lane + 有声时长；输出 = `turngate.classify` 的裁决。
  **不读 `ws`、不写 `gen`、不认识 UI**（发帧与 asr 转写留在 Session 的编排方法里）。
- 判定规则**不在本文件**：唯一真源是 `turngate.py` 的纯函数 `classify`。
  本类只做两件事——持有状态、组装 `GateContext`（2026-11-14 收口）。

拆分纪律：`session/tests/test_session.py` 的打断用例一条不改、一条不许放宽；
行为等价以「全量 pytest 绿」为准。
"""
from __future__ import annotations

from . import turngate
from .turngate import ECHO_RECENT_SENTENCES, GateContext, Verdict

BARGE_SR = 16000  # 上行协议固定 16k（与 config audio.in.sample_rate 同源）


def _is_question(sent: str) -> bool:
    """AI 上句是不是问句（空闲期「嗯」= 回答，必须放行）。

    只看句尾问号与「吗」：不做语义解析，宁可漏放也不误把陈述句当问句。
    """
    s = (sent or "").strip()
    return s.endswith(("?", "？", "吗", "吗？", "吗?"))


class BargeJudge:
    """打断判据持有者。策略参数（关键词表 / 最短音频秒数）构造注入，可运行期覆盖。"""

    def __init__(self, *, keywords: list[str], min_audio_s: float,
                 min_voice_ms: int = 500, min_text_chars: int = 2):
        # 默认值只在装配侧一处（session.py 的 getattr）：这里再给一份会随改动静默漂移。
        self.keywords: list[str] = keywords
        self.min_audio_s: float = min_audio_s
        # 自动档两道闸（2026-11-08 拍板）：只响不算（要持续有声），只算也不够（要有实义字）。
        self.min_voice_ms: int = min_voice_ms
        self.min_text_chars: int = min_text_chars
        # 最近**真正下发过音频**的 AI 句子（回声判定唯一基准）：麦克风串进来的外放声
        # 会被 ASR 转写成它的子串，若不拦，AI 说「你可以打断我」就会自己打断自己。
        # 只跟最近两句比，避免拿整轮全文误杀（用户复述更早的句子是合法输入）。
        self.ai_recent_sentences: list[str] = []
        self.ai_asked_question: bool = False
        # 本句已消费的打断关键词（收句时从文本里剥掉；partial 是累积文本，同词反复命中）
        self.hits: list[str] = []

    # --- 回声基准 ---

    def note_ai_sentence(self, sent: str):
        """记一句真正下发过音频的 AI 文本；回声判定只保留最近两句。"""
        self.ai_recent_sentences.append(sent)
        del self.ai_recent_sentences[:-ECHO_RECENT_SENTENCES]
        self.ai_asked_question = _is_question(sent)

    def context(self) -> GateContext:
        """当前判定快照：规则表只认这个结构，不回头读本类可变字段。"""
        return GateContext(
            keywords=tuple(self.keywords),
            ai_recent=tuple(self.ai_recent_sentences),
            min_voice_ms=self.min_voice_ms,
            min_text_chars=self.min_text_chars,
            ai_asked_question=self.ai_asked_question,
        )

    def classify(self, norm: str, *, lane: str,
                 voice_ms: int = 0) -> tuple[Verdict, str]:
        """统一入句闸（唯一入口）：五条调用路径共用，规则见 `turngate.classify`。"""
        return turngate.classify(norm, lane=lane, voice_ms=voice_ms, ctx=self.context())

    # --- 关键词消费记录 ---

    def note_hit(self, hit: str):
        """partial 累积文本同一关键词会反复命中，入列去重。"""
        if hit not in self.hits:
            self.hits.append(hit)

    def take_hits(self) -> list[str]:
        """收句时消费掉本句 hits（取走并清零）。"""
        hits, self.hits = self.hits, []
        return hits

    # --- 复位 ---

    def reset(self):
        """会话级复位（reset 帧）：残留关键词不得剥到下一句；回声基准一并作废。"""
        self.hits = []
        self.ai_recent_sentences.clear()
        self.ai_asked_question = False

    # --- 纯函数 ---

    @staticmethod
    def strip_keywords(text: str, hits: list[str]) -> str:
        """剥掉这句里被消费掉的**开头命令词**（连同前导语气词/标点）。

        「打断，帮我讲个笑话」→「帮我讲个笑话」；「嗯，打断，停下」→「停下」（只剥第一个）。
        与 `turngate.command_span` 同一口径：命令词只认开头，所以句中出现的同词
        **不再替换**（原来「句中替换一次」的分支已删——那种命中在新判定下不会产生）。
        """
        out = (text or "").strip()
        for k in dict.fromkeys(hits):
            span = turngate.command_span(out, k)
            if span is not None:
                out = out[span[1]:]
                break
        return out.strip("，,。.、！!？? ")

    def min_pcm_bytes(self) -> int:
        """参与整句打断判定的最短音频字节数（16k 单声道 16bit：秒数 × 32000）。"""
        return int(self.min_audio_s * BARGE_SR) * 2
