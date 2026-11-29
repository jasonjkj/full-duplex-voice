// 连接生命周期守护（link.ts）—— 2026-11-05 审计 C/D 项。
// 这些决策原先全埋在 voice.ts 的 DOM/WebSocket 回调里，web/test 一行都测不到；
// 抽成纯逻辑后，用假 socket + 假计时器就能钉住「OPEN 但无 ready → 必须 close 并排下一轮」。
import test from "node:test";
import assert from "node:assert/strict";

import { decideConnect } from "../.test-build/link.js";
import { ReadyWatch, READY_TIMEOUT_MS } from "../.test-build/link.js";
import { ReconnectChain } from "../.test-build/protocol.js";

/** 假计时器：advance(ms) 只跑已到点的任务，pending() 看还有几轮定时器挂着。 */
function fakeClock() {
  let now = 0;
  let id = 0;
  const jobs = new Map();
  return {
    api: {
      set(fn, ms) {
        jobs.set(++id, { at: now + ms, fn });
        return id;
      },
      clear(handle) { jobs.delete(handle); },
    },
    advance(ms) {
      now += ms;
      for (const [key, job] of [...jobs]) {
        if (job.at <= now) { jobs.delete(key); job.fn(); }
      }
    },
    pending() { return jobs.size; },
  };
}

const backoff = (n) => Math.min(30000, 1000 * 2 ** (n - 1));

test("C decideConnect：已有 CONNECTING 悬空时必须排下一轮，不得像旧实现直接 return", () => {
  assert.equal(decideConnect("none"), "proceed");
  assert.equal(decideConnect("connected"), "ignore",
    "已经接通就别再建链");
  assert.equal(decideConnect("connecting"), "schedule",
    "CONNECTING 长挂：旧实现 return 把这次重试吞掉，重连链就此熄灭");
  assert.equal(decideConnect("open-pending-ready"), "schedule",
    "OPEN 但没 ready：交给 ready 超时守护 close，同时也要保证还有下一轮");
});

test("C ready 前握手超时：OPEN 但服务端从不发 ready → 限定时间内必须 close 并排下一轮", () => {
  const clock = fakeClock();
  const sock = { readyState: 1, closed: 0, close() { this.closed++; this.readyState = 3; } };
  let retries = 0;
  const chain = new ReconnectChain(clock.api, () => { retries++; }, backoff);
  const guard = new ReadyWatch(clock.api, READY_TIMEOUT_MS, () => sock.close());

  guard.arm();                       // 对应 voice.ts 的 sock.onopen
  assert.equal(guard.armed, true, "OPEN 之后必须起计时（否则半开连接永远判不出来）");
  clock.advance(READY_TIMEOUT_MS - 1);
  assert.equal(sock.closed, 0, "时限内不得提前断开");

  clock.advance(1);
  assert.equal(sock.closed, 1, "超时未 ready 必须主动 close");
  assert.equal(guard.armed, false, "超时触发后计时器必须撤掉，不得重复告警");

  // close 之后 socket 走 onclose → voice.ts 续链；这里断言链没熄灭
  chain.onFailure("closed");
  assert.equal(chain.pending, true, "close 之后必须还有下一轮重连");
  clock.advance(1000);
  assert.equal(retries, 1);
});

test("C ready 正常到达：disarm 之后到点也不得再触发", () => {
  const clock = fakeClock();
  let fired = 0;
  const guard = new ReadyWatch(clock.api, READY_TIMEOUT_MS, () => fired++);
  guard.arm();
  guard.clear();                     // 对应 voice.ts 的 onReady
  clock.advance(READY_TIMEOUT_MS * 3);
  assert.equal(fired, 0, "已经 ready 的连接不得被握手超时误杀");
  assert.equal(clock.pending(), 0, "不得留下未撤的定时器");
});

test("C 重复 arm 只留最后一个定时器（重连风暴时不得叠加）", () => {
  const clock = fakeClock();
  let fired = 0;
  const guard = new ReadyWatch(clock.api, READY_TIMEOUT_MS, () => fired++);
  guard.arm();
  guard.arm();
  assert.equal(clock.pending(), 1);
  clock.advance(READY_TIMEOUT_MS);
  assert.equal(fired, 1);
});

test("C CONNECTING 悬空时的裁决接到重连链：不会让链悬空", () => {
  const clock = fakeClock();
  let retries = 0;
  const chain = new ReconnectChain(clock.api, () => { retries++; }, backoff);
  const decision = decideConnect("connecting");
  if (decision === "schedule") chain.onFailure("net");
  assert.equal(chain.pending, true, "裁决为 schedule 时必须真的排下一次");
  clock.advance(1000);
  assert.equal(retries, 1);
});
