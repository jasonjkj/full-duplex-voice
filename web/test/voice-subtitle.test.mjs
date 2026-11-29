/**
 * P1-2 逐句字幕：真正的接线在 voice.ts（服务端 sentence 事件 → 开播点亮 → 停播熄灭）。
 * 纯定位逻辑在 subtitle.test.mjs，这里钉住「什么时候点亮 / 什么时候熄」。
 */
import test from "node:test";
import assert from "node:assert/strict";

import { installFakeEnv } from "./support/fake-env.mjs";

const control = installFakeEnv();
const voice = await import("../.test-build-audio/voice.testable.js");

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const speaking = () => control.highlights.get("speaking");

/** 准备一个已吐出正文的气泡，并把两句原文都登记好。 */
function prepareBubble() {
  voice.appendAiText("第一句。第二句。");
  voice.markSentenceText(0, "第一句。");
  voice.markSentenceText(1, "第二句。");
}

test("P1-2 点亮：正在念第 2 句时高亮落在正文的对应区间", () => {
  prepareBubble();
  voice.setSpeakingSentence(1);
  const hl = speaking();
  assert.ok(hl, "应当注册 speaking 高亮");
  const r = hl.ranges[0];
  assert.equal(r.startContainer.data, "第一句。第二句。");
  assert.equal(r.startOffset, 4, "「第二句。」起点");
  assert.equal(r.endOffset, 8, "「第二句。」终点");
});

test("P1-2 熄灭：setSpeakingSentence(-1) 撤掉高亮", () => {
  voice.setSpeakingSentence(-1);
  assert.equal(speaking(), undefined);
});

test("P1-2 开播才点亮：音频入队时还不亮，到时间轴起点才亮", async () => {
  prepareBubble();
  voice.ensurePlayCtx();
  const ctx = control.contexts[0];
  ctx.currentTime = 0;
  voice.stopPlayback(true);

  voice.playPcmPiece(new Int16Array([0, 0]).buffer, 0, { channels: 1, rate: 8000 }, 1);
  assert.equal(speaking(), undefined, "刚入队（还没出声）不得点亮");

  await sleep(80); // PLAY_LEAD_SEC = 0.03
  const hl = speaking();
  assert.ok(hl, "到点后应当点亮");
  assert.equal(hl.ranges[0].startOffset, 4);
});

test("P1-2 打断：stopPlayback 立即熄灯，且未到点的下一句不会再点亮", async () => {
  prepareBubble();
  voice.setSpeakingSentence(0);
  assert.ok(speaking(), "前置：打断前有高亮");

  voice.stopPlayback(false);
  assert.equal(speaking(), undefined, "停播后高亮必须立刻消失");

  await sleep(80);
  assert.equal(speaking(), undefined, "已撤销的定时器不得把句子点亮");
});

test("P1-2 越界：句子原文还没到（正文没追上）时不亮，也不抛", () => {
  voice.appendAiText("第三句还没显示。");
  voice.markSentenceText(0, "完全对不上的句子。");
  assert.doesNotThrow(() => voice.setSpeakingSentence(0));
  assert.equal(speaking(), undefined, "定位不到宁可高亮，也不能亮错区间");
});
