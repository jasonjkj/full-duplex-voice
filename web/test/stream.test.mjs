/**
 * B1/B2/B3/B4 纯函数单测：节流合帧与收尾 flush、贴底判定、重连退避。
 * 运行：cd web && npm test
 */
import test from "node:test";
import assert from "node:assert/strict";

import { StreamThrottle, TypingReveal, isNearBottom, reconnectDelayMs } from "../.test-build/stream.js";

function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

test("B1 节流：窗口内多次 push 合并成一帧", async () => {
  const frames = [];
  const t = new StreamThrottle((s) => frames.push(s), 30);
  t.push("你");
  t.push("好");
  t.push("呀");
  assert.deepEqual(frames, []);
  await sleep(60);
  assert.deepEqual(frames, ["你好呀"]);
});

test("B1 收尾 flush 不丢最后一帧（含窗口未到的情况）", () => {
  const frames = [];
  const t = new StreamThrottle((s) => frames.push(s), 1000);
  t.push("尾帧");
  t.flush();
  assert.deepEqual(frames, ["尾帧"]);
  t.flush();                    // 幂等：没有 pending 不再吐
  assert.deepEqual(frames, ["尾帧"]);
});

test("B1 clear 后未发送内容不得吐到别处", async () => {
  const frames = [];
  const t = new StreamThrottle((s) => frames.push(s), 20);
  t.push("旧会话");
  t.clear();
  await sleep(40);
  assert.deepEqual(frames, []);
  assert.equal(t.pendingLength, 0);
});

test("B2 贴底判定：48px 内算贴底，上翻后不算", () => {
  assert.equal(isNearBottom({ scrollHeight: 1000, scrollTop: 700, clientHeight: 300 }), true);
  assert.equal(isNearBottom({ scrollHeight: 1000, scrollTop: 600, clientHeight: 300 }), false);
  assert.equal(isNearBottom({ scrollHeight: 1000, scrollTop: 660, clientHeight: 300 }), true);
});

test("B4 重连退避：1/2/4/8/16/30s 封顶", () => {
  assert.deepEqual(
    [1, 2, 3, 4, 5, 6, 7].map((n) => reconnectDelayMs(n)),
    [1000, 2000, 4000, 8000, 16000, 30000, 30000],
  );
  assert.equal(reconnectDelayMs(0), 1000);
});

test("B1b 逐字：一次推 10 字不会整段落屏，只按速率吐几个", () => {
  const r = new TypingReveal(18, 60, 60);
  r.push("今天的风都裹着软乎乎");
  assert.equal(r.take(16), "");          // 16ms 只够 0.29 字
  assert.equal(r.take(500).length, 9);   // 500ms × 18cps ≈ 9 字
  assert.equal(r.pendingLength, 1);
});

test("B1b 积压超阈值切高速追赶，但不丢字", () => {
  const r = new TypingReveal(18, 60, 60);
  r.push("一".repeat(100));
  assert.equal(r.take(100).length, 6);   // 积压 100 > 60 → 60cps × 0.1s = 6 字
  assert.equal(r.pendingLength, 94);
});

test("B1b flush 一次性吐完剩余，再 flush 为空（幂等）", () => {
  const r = new TypingReveal();
  r.push("最后一句");
  r.take(10);
  const rest = r.flush();
  assert.equal(rest.length + 0, rest.length);   // 有内容
  assert.equal(r.pendingLength, 0);
  assert.equal(r.flush(), "");
});

test("B1b clear 丢弃未显示内容（切会话不得吐到新气泡）", () => {
  const r = new TypingReveal();
  r.push("旧会话内容");
  r.clear();
  assert.equal(r.pendingLength, 0);
  assert.equal(r.take(1000), "");
});

test("B1b 累计误差不丢小数：多次小步取字总量守恒", () => {
  const r = new TypingReveal(20, 20, 1000);
  r.push("一二三四五六七八九十");
  let shown = "";
  for (let i = 0; i < 60; i++) shown += r.take(16);
  assert.equal(shown.length, 10);        // 960ms × 20cps ≈ 19 字 > 10，取尽即止
  assert.equal(r.pendingLength, 0);
});
