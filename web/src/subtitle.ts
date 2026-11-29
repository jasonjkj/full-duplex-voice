/**
 * 逐句字幕定位（纯函数，不碰 DOM）：在一整段 AI 正文里找出第 index 句的区间。
 *
 * 与 Android 侧 sentenceRange 同规则：顺序查找而非前缀和 —— 正文可能因为
 * 插图中的截断而不等于所有句子的完整拼接；目标句找不到就返回 null，
 * 宁可不亮，也不亮错行。
 */
export interface SentenceRange {
  start: number;
  end: number;
}

export function locateSentenceRange(
  body: string,
  sentences: string[],
  index: number
): SentenceRange | null {
  if (!body || index < 0 || index >= sentences.length) return null;
  const target = (sentences[index] || "").trim();
  if (!target) return null;
  let cursor = 0;
  for (let k = 0; k <= index; k++) {
    const s = (sentences[k] || "").trim();
    if (!s) continue;
    const at = body.indexOf(s, cursor);
    if (at < 0) {
      if (k === index) return null;
      continue; // 该句已被媒体插入截掉，不影响后续定位
    }
    if (k === index) return { start: at, end: at + s.length };
    cursor = at + s.length;
  }
  return null;
}
