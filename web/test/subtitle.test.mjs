/**
 * 逐句字幕定位单测（与服务端 sentence 事件、Android sentenceRange 同规则）。
 * 运行：cd web && npm test
 */
import test from "node:test";
import assert from "node:assert/strict";

import { locateSentenceRange } from "../.test-build/subtitle.js";

const sentences = ["第一句。", "第二句。", "第三句。"];

test("定位正在朗读的那一句", () => {
  assert.deepEqual(
    locateSentenceRange("第一句。第二句。第三句。", sentences, 1),
    { start: 4, end: 8 }
  );
});

test("正文还没追上时不亮（宁可不亮，不能亮错）", () => {
  assert.equal(locateSentenceRange("第一句。", sentences, 2), null);
});

test("越界返回 null", () => {
  assert.equal(locateSentenceRange("第一句。", sentences, 3), null);
  assert.equal(locateSentenceRange("第一句。", sentences, -1), null);
});

test("重复句子按顺序取第 index 个", () => {
  const dup = ["好。", "好。"];
  assert.deepEqual(locateSentenceRange("好。好。", dup, 1), { start: 2, end: 4 });
});

test("插图截断后正文只剩后半段也能定位", () => {
  assert.deepEqual(locateSentenceRange("第二句。", sentences, 1), { start: 0, end: 4 });
});

test("空白句不亮", () => {
  assert.equal(locateSentenceRange("第一句。", ["第一句。", "  "], 1), null);
});
