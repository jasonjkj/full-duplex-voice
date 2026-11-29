/**
 * Web 协议纯函数单测（Node 原生 node:test，无第三方依赖）。
 * 覆盖 A2 gen 复位、A3 握手封口、A4 hello/历史、A5 事件收窄、
 * A6 帧解析（含 last 缺省与坏帧）、A7 playback_done 门控。
 * 运行：cd web && npm test   （tsc 先编到 .test-build/，再跑 node --test）
 */
import test from "node:test";
import assert from "node:assert/strict";

import {
  newConnectionClock,
  startTurn,
  outboundAllowed,
  buildHello,
  historyWindow,
  narrowServerEvent,
  parseDownlinkFrame,
  playbackDoneAllowed,
  MediaAssembler,
  KNOWN_EVENT_TYPES,
  PingWatch,
  ReconnectChain,
  adoptSessionId,
} from "../.test-build/protocol.js";

function makeFrame(header, payload = new Uint8Array([7, 8, 9])) {
  const json = new TextEncoder().encode(JSON.stringify(header));
  const buf = new Uint8Array(4 + json.byteLength + payload.byteLength);
  new DataView(buf.buffer).setUint32(0, json.byteLength, false);
  buf.set(json, 4);
  buf.set(payload, 4 + json.byteLength);
  return buf.buffer;
}

test("A2 新连接时钟归零：gen=0、无定界帧、无在途分片、能力位清零", () => {
  const c = newConnectionClock();
  assert.equal(c.gen, 0);
  assert.equal(c.turnFinalGen, null);
  assert.equal(c.streamReceiving, false);
  assert.equal(c.turnFinalCapable, false);   // 复用上一条连接的能力位会误判门控
});

test("P2 新轮开始复位定界帧与分片态（上一轮的 turn_final 不得放行新轮）", () => {
  const st = startTurn({ turnFinalGen: 4, streamReceiving: true });
  assert.equal(st.turnFinalGen, null);
  assert.equal(st.streamReceiving, false);
});

test("A3 握手封口：只有 hello 能在 ready 前发出", () => {
  assert.equal(outboundAllowed("session.hello", false), true);
  for (const kind of ["ping", "input.barge_in", "output.playback_done", "session.reset"]) {
    assert.equal(outboundAllowed(kind, false), false, `${kind} 不应在握手前发出`);
    assert.equal(outboundAllowed(kind, true), true, `${kind} 在握手后应放行`);
  }
});

test("A4 hello 缺省不带 session_id/history（行为与改造前一致）", () => {
  const hello = buildHello();
  assert.deepEqual(hello.accept_audio, ["pcm", "mp3"]);
  assert.equal("session_id" in hello, false);
  assert.equal("history" in hello, false);
});

test("A4 hello 带上会话与历史（空值不占位）", () => {
  const hello = buildHello({
    sessionId: " s-1 ",
    history: [{ role: "user", content: "你好" }, { role: "assistant", content: "在" }],
  });
  assert.equal(hello.session_id, "s-1");
  assert.equal(hello.history.length, 2);
  const blank = buildHello({ sessionId: "  ", history: [{ role: "user", content: "  " }] });
  assert.equal("session_id" in blank, false);
  assert.equal("history" in blank, false);
});

test("A4 historyWindow：过滤非法项并只保留最近 N 条", () => {
  const list = Array.from({ length: 30 }, (_, i) => ({ role: "user", content: `m${i}` }));
  list.push({ role: "system", content: "非法角色" });
  list.push({ role: "assistant", content: "   " });
  const win = historyWindow(list, 20);
  assert.equal(win.length, 20);
  assert.equal(win[0].content, "m10");
  assert.ok(win.every((m) => m.role === "user" || m.role === "assistant"));
});

test("A5 未知事件丢弃，已知事件透传", () => {
  assert.equal(narrowServerEvent(null), null);
  assert.equal(narrowServerEvent("x"), null);
  assert.equal(narrowServerEvent({ type: "mystery" }), null);
  const ready = narrowServerEvent({ type: "session.ready", protocol: 1 });
  assert.equal(ready.type, "session.ready");
});

test("P1-3 media_abort 进已知事件表并透传（不得被未知事件闸丢掉）", () => {
  assert.equal(KNOWN_EVENT_TYPES.has("response.media.abort"), true);
  const ev = narrowServerEvent({ type: "response.media.abort", gen: 2, seq: 5, reason: "interrupt" });
  assert.equal(ev.type, "response.media.abort");
  assert.equal(ev.gen, 2);
  assert.equal(ev.seq, 5);
});

test("P1-2 sentence 进已知事件表并透传（逐句字幕不得被未知事件闸丢掉）", () => {
  assert.equal(KNOWN_EVENT_TYPES.has("response.audio.sentence"), true);
  const ev = narrowServerEvent({ type: "response.audio.sentence", gen: 1, i: 2, text: "第三句。" });
  assert.equal(ev.type, "response.audio.sentence");
  assert.equal(ev.i, 2);
  assert.equal(ev.text, "第三句。");
});

test("二期-4 pause / resume 进已知事件表并透传（否则客户端会当成未知事件丢掉）", () => {
  for (const type of ["response.audio.pause", "response.audio.resume"]) {
    assert.equal(KNOWN_EVENT_TYPES.has(type), true);
    const ev = narrowServerEvent({ type, gen: 4, seq: 9 });
    assert.equal(ev.type, type);
    assert.equal(ev.gen, 4);
    assert.equal(ev.seq, 9);
  }
});

test("A6 帧解析：头 + payload，last 缺省为 true", () => {
  const f = makeFrame({ type: "audio", gen: 3, seq: 7, sentence: 1, mime: "pcm" });
  const parsed = parseDownlinkFrame(f);
  assert.ok(parsed);
  assert.equal(parsed.header.last, true);
  assert.equal(parsed.header.gen, 3);
  assert.deepEqual([...new Uint8Array(parsed.payload)], [7, 8, 9]);
});

test("A6 帧解析：last=false 原样保留（分片未结束）", () => {
  const parsed = parseDownlinkFrame(makeFrame({
    type: "audio", gen: 1, seq: 2, sentence: 1, mime: "pcm", last: false,
  }));
  assert.equal(parsed.header.last, false);
});

test("A6 坏帧返回 null，不抛错", () => {
  assert.equal(parseDownlinkFrame(new ArrayBuffer(0)), null);
  assert.equal(parseDownlinkFrame(new ArrayBuffer(2)), null);
  const badLen = new ArrayBuffer(8);
  new DataView(badLen).setUint32(0, 99, false);
  assert.equal(parseDownlinkFrame(badLen), null);
  // 合法长度但头不是合法 JSON
  const raw = new Uint8Array(8);
  new DataView(raw.buffer).setUint32(0, 4, false);
  raw.set([0x7b, 0x7b, 0x7b, 0x7b], 4); // "{{{{"
  assert.equal(parseDownlinkFrame(raw.buffer), null);
});

test("A6 分片媒体缺 gen/seq 判坏帧", () => {
  assert.equal(parseDownlinkFrame(makeFrame({ type: "image", seq: 1, mime: "image/png" })), null);
  assert.ok(parseDownlinkFrame(makeFrame({ type: "image", gen: 1, seq: 1, mime: "image/png" })));
});

test("P1-3 MediaAssembler：乱序凑齐、last 缺省即单片", () => {
  const asm = new MediaAssembler();
  // 尾片先到：先记下 last=1，缺 part 0 → 还不能出成品
  assert.equal(asm.push({ type: "image", gen: 1, seq: 1, mime: "image/png",
                          part: 1, last: true }, new Uint8Array([3, 4]).buffer), null);
  const done = asm.push({ type: "image", gen: 1, seq: 1, mime: "image/png",
                          part: 0, last: false }, new Uint8Array([1, 2]).buffer);
  assert.deepEqual([...done.bytes], [1, 2, 3, 4]);
  assert.equal(asm.size, 0);

  const single = asm.push({ type: "image", gen: 2, seq: 2, mime: "image/png" },
                          new Uint8Array([9]).buffer);
  assert.deepEqual([...single.bytes], [9]);
});

test("P1-3 media_abort 撤桶：被打断的半截图不得再拼出来", () => {
  const asm = new MediaAssembler();
  asm.push({ type: "image", gen: 1, seq: 7, mime: "image/png", part: 0, last: false },
           new Uint8Array([1]).buffer);
  assert.equal(asm.size, 1);
  assert.equal(asm.abort(1, 7), true);          // gen:seq 命中 → 删桶
  assert.equal(asm.size, 0);
  assert.equal(asm.abort(1, 7), false);         // 已删过：幂等
  // 撤桶后再来尾片：不得凭残片拼出半张图
  assert.equal(asm.push({ type: "image", gen: 1, seq: 7, mime: "image/png",
                          part: 1, last: true }, new Uint8Array([2]).buffer), null);
});

test("P1-3 MediaAssembler 超时回收：漏发 last 的半截桶不会一直吃内存", () => {
  let now = 1000;
  const asm = new MediaAssembler(500, () => now);
  asm.push({ type: "video", gen: 3, seq: 1, mime: "video/mp4", part: 0, last: false },
           new Uint8Array([1]).buffer);
  assert.equal(asm.size, 1);
  now += 600;
  assert.equal(asm.sweep(), 1);                 // 超过 ttl → 丢
  assert.equal(asm.size, 0);
});

test("A7 playback_done：队列空 + 非分片 + 本轮 turn_final 三者同时成立", () => {
  const base = { playingCount: 0, streamReceiving: false, turnFinalCapable: true,
                 turnFinalGen: 4, currentGen: 4 };
  assert.equal(playbackDoneAllowed(base), true);
  assert.equal(playbackDoneAllowed({ ...base, playingCount: 1 }), false);
  assert.equal(playbackDoneAllowed({ ...base, streamReceiving: true }), false);
  assert.equal(playbackDoneAllowed({ ...base, turnFinalGen: null }), false);
  assert.equal(playbackDoneAllowed({ ...base, turnFinalGen: 3 }), false);
  // 老服务端没有 turn_final 能力位 → 退回旧行为（只看队列与分片态）
  assert.equal(playbackDoneAllowed({ ...base, turnFinalCapable: false, turnFinalGen: null }), true);
});

// ============ P0：心跳死链 + 自动重连链（2026-11-05 审计已复现的两条） ============

/** 假计时器：不睡墙钟，直接记录「还有哪些退避定时器待触发」。 */
function fakeTimers() {
  const pending = new Map();
  let nextId = 1;
  return {
    api: {
      set(fn, ms) {
        const id = nextId++;
        pending.set(id, { fn, ms });
        return id;
      },
      clear(handle) {
        pending.delete(handle);
      },
    },
    delays() { return [...pending.values()].map((t) => t.ms); },
    fireAll() {
      const jobs = [...pending.values()];
      pending.clear();
      for (const j of jobs) j.fn();
    },
  };
}

const backoff = (n) => Math.min(30000, 1000 * 2 ** (n - 1));

test("P0 心跳：满 2 个周期仍无 pong 必须判死链（旧实现永不触发）", () => {
  const w = new PingWatch(20000);
  const actions = [0, 20000, 40000].map((t) => w.onTick(t));
  assert.deepEqual(actions.slice(0, 2), ["send", "send"],
    "第 1 个周期内必须耐心等待，不得误判断线");
  assert.equal(actions[2], "dead",
    "第 2 个周期届满仍未回 pong → 必须判死链（口径与注释/契约一致：2 个周期 = 40s）");
});

test("P0 心跳：pong 正常回应时永不误判断死（200s 全程）", () => {
  const w = new PingWatch(20000);
  for (let t = 0; t <= 200000; t += 20000) {
    assert.equal(w.onTick(t), "send", `t=${t} 每 tick 都有 pong，不得判死`);
    w.onPong();
  }
});

test("P0 心跳：判死后打点清零，下个 tick 重新计时", () => {
  const w = new PingWatch(20000);
  assert.equal(w.onTick(0), "send");
  assert.equal(w.onTick(40000), "dead");
  assert.equal(w.pendingSince, null);
  assert.equal(w.onTick(80000), "send");
  assert.equal(w.pendingSince, 80000);
  assert.equal(w.onTick(100000), "send");
});

test("P0 重连链：断线后首次重连换票 net 失败必须仍排下一次退避", () => {
  const clock = fakeTimers();
  let retries = 0;
  const chain = new ReconnectChain(clock.api, () => { retries++; }, backoff);
  // ① 断线 → 排第 1 次重连（1s 退避）
  assert.equal(chain.onFailure("closed").scheduled, true);
  assert.deepEqual(clock.delays(), [1000], "断线后应先有一个 1s 退避定时器");
  clock.fireAll();                                  // ② 第 1 次重连发起
  assert.equal(retries, 1);
  // ③ 该次换票遇到服务端重启的 502（net）→ 重连链不得熄灭
  const plan = chain.onFailure("net");
  assert.deepEqual(clock.delays(), [2000],
    "net 失败后必须仍有待触发的下一次定时器（旧实现此处为空）");
  assert.equal(plan.scheduled, true);
  assert.equal(plan.attempt, 2);
  assert.equal(chain.pending, true);
});

test("P0 重连链：net 连续失败一路续链，次数递增且封顶 30s", () => {
  const clock = fakeTimers();
  let retries = 0;
  const chain = new ReconnectChain(clock.api, () => { retries++; }, backoff);
  for (const ms of [1000, 2000, 4000, 8000, 16000, 30000, 30000]) {
    const plan = chain.onFailure("net");
    assert.equal(plan.scheduled, true, "net 失败不得熄灭自动重连链");
    assert.equal(plan.delayMs, ms);
    clock.fireAll();
  }
  assert.equal(retries, 7);
});

test("P0 重连链：auth（401/403）与用户主动连接失败必须停", () => {
  const clock = fakeTimers();
  const chain = new ReconnectChain(clock.api, () => {}, backoff);
  assert.equal(chain.onFailure("auth").scheduled, false);
  assert.deepEqual(clock.delays(), []);
  assert.equal(chain.pending, false);
  // 「手动连接失败不续链」现在由 voice.ts 的 `if (auto)` 把关，链本身不再有 auto 参数
  // （旧 onFailure(auto, kind) 的 auto 在生产永远传 true，是测不到的死参数）
});

test("P0 重连链：连续失败 10 次后停链，等用户手动重连（2026-11-08 拍板）", () => {
  const clock = fakeTimers();
  let retries = 0;
  const chain = new ReconnectChain(clock.api, () => { retries++; }, backoff);
  for (let i = 1; i <= 10; i++) {
    assert.equal(chain.onFailure("net").scheduled, true, `第 ${i} 次仍应排下一次`);
    clock.fireAll();
  }
  assert.equal(retries, 10);
  const plan = chain.onFailure("net");
  assert.equal(plan.scheduled, false, "第 11 次失败后不得再排退避");
  assert.equal(chain.pending, false);
  assert.equal(chain.exhausted, true);
  assert.equal(chain.onFailure("net").scheduled, false, "已停链，再次失败仍不续");
  // 用户手动重连（收到 ready）后重新从 1s 起算
  chain.onConnected();
  assert.equal(chain.exhausted, false);
  assert.equal(chain.onFailure("net").delayMs, 1000);
});

test("P0 重连链：连上后退避计数归零（下一次重新从 1s 起）", () => {
  const clock = fakeTimers();
  const chain = new ReconnectChain(clock.api, () => {}, backoff);
  chain.onFailure("net");
  chain.onFailure("net");
  clock.fireAll();
  assert.equal(chain.attempts, 2);
  chain.onConnected();
  assert.equal(chain.attempts, 0);
  assert.equal(chain.pending, false);
  assert.deepEqual(clock.delays(), []);
  assert.equal(chain.onFailure("net").delayMs, 1000);
});

test("P0 重连链：cancel 撤掉在途定时器（用户主动连接/致命错误）", () => {
  const clock = fakeTimers();
  let retries = 0;
  const chain = new ReconnectChain(clock.api, () => { retries++; }, backoff);
  chain.onFailure("closed");
  assert.deepEqual(clock.delays(), [1000]);
  chain.cancel();
  assert.deepEqual(clock.delays(), []);
  clock.fireAll();                                  // 已撤销：不得再触发
  assert.equal(retries, 0);
});

// ============ D1：session.state 换代键采纳（2026-11-22） ============
test("D1 会话键：state 下发非空 session_id 必须覆盖本地键（reset 后重连不再接回旧会话）", () => {
  assert.equal(adoptSessionId("old-key", "new-key"), "new-key");
});

test("D1 会话键：state 未下发 session_id 时保持本地键（兼容老服务端，不得清空）", () => {
  assert.equal(adoptSessionId("old-key", undefined), "old-key");
  assert.equal(adoptSessionId("old-key", null), "old-key");
  assert.equal(adoptSessionId("old-key", ""), "old-key");
  assert.equal(adoptSessionId("old-key", "   "), "old-key");
});

test("D1 会话键：本地无键时也不得采纳空白串", () => {
  assert.equal(adoptSessionId(null, ""), null);
  assert.equal(adoptSessionId(null, "new-key"), "new-key");
});
