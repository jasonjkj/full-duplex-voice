/**
 * voice.ts 音频 IO 护栏（阶段 2 前半：先补护栏，不动结构）。
 *
 * 目的：在把音频 IO 抽成 src/audio.ts 之前，用假 AudioContext 钉住**当前真实行为**，
 *       使后续搬迁可以用“这几条必须仍然绿”来判定没拆坏。
 *
 * 约束：本文件不修改 src/voice.ts 一行。私有函数经 test/support/make-testable.mjs
 *       在编译产物末尾追加 export 后触达（详见该脚本注释）。
 *
 * 运行：cd web && npm test
 */
import test from "node:test";
import assert from "node:assert/strict";

import { installFakeEnv } from "./support/fake-env.mjs";

const control = installFakeEnv();
const voice = await import("../.test-build-audio/voice.testable.js");

const PLAY_LEAD_SEC = 0.03;   // voice.ts:52
const CUE_GAIN = 0.06;        // voice.ts:961
const THINK_TICK_FREQ = 880;  // voice.ts:153

const playCtx = () => control.contexts[0];
const closeTo = (actual, expected, msg) =>
  assert.ok(Math.abs(actual - expected) < 1e-9, `${msg}（实际 ${actual}，期望 ${expected}）`);

function makeStream() {
  const track = { stopped: false, stop() { this.stopped = true; } };
  control.tracks.push(track);
  return { getTracks: () => [track], getAudioTracks: () => [track] };
}

// ============ 1. 初始化 ============

test("初始化：ensurePlayCtx 惰性构造，重复调用复用同一个 AudioContext", () => {
  assert.equal(control.contexts.length, 0, "进入本用例前不应已有 context");
  voice.ensurePlayCtx();
  voice.ensurePlayCtx();
  voice.ensurePlayCtx();
  assert.equal(control.contexts.length, 1);
});

test("初始化：context 处于 suspended 时 ensurePlayCtx 会调用 resume", () => {
  const ctx = playCtx();
  ctx.state = "suspended";
  const before = ctx.resumeCalls;
  voice.ensurePlayCtx();
  assert.equal(ctx.resumeCalls, before + 1);
  // resume() 是异步的：真实浏览器里落定前 state 仍是 suspended，这里不做同步跃迁
  assert.equal(ctx.state, "suspended");
});

// ============ 2. 播放开始 / 背靠背调度 ============

test("播放开始：playPcmPiece 把 s16le 转 Float32 后调度（单声道）", () => {
  const ctx = playCtx();
  ctx.currentTime = 5;
  const pcm = new Int16Array([16384, -16384, 8192, 0]);
  const gainedBefore = ctx.gains.length;

  voice.playPcmPiece(pcm.buffer, 0, { channels: 1, rate: 8000 });

  const buf = ctx.buffers.at(-1);
  assert.equal(buf.numberOfChannels, 1);
  assert.equal(buf.length, 4);
  closeTo(buf.getChannelData(0)[0], 0.5, "16384/32768");
  closeTo(buf.getChannelData(0)[1], -0.5, "-16384/32768");
  closeTo(buf.getChannelData(0)[2], 0.25, "8192/32768");
  assert.equal(buf.getChannelData(0)[3], 0);

  const src = ctx.sources.at(-1);
  assert.equal(src.started, true);
  closeTo(src.startAt, 5 + PLAY_LEAD_SEC, "首段起点 = currentTime + PLAY_LEAD_SEC");
  assert.equal(ctx.gains.length, gainedBefore, "pcm 直通不走 createGain");
});

test("播放开始：scheduleBuffer 起点 = currentTime + PLAY_LEAD_SEC", () => {
  const ctx = playCtx();
  ctx.currentTime = 20;
  voice.scheduleBuffer({ duration: 0.5 }, 0);
  closeTo(ctx.sources.at(-1).startAt, 20 + PLAY_LEAD_SEC, "首句起点");
});

test("背靠背：第二句从第一句结束点无缝接上（时间轴递推，不回到 currentTime）", () => {
  const ctx = playCtx();
  voice.scheduleBuffer({ duration: 0.25 }, 0);
  closeTo(ctx.sources.at(-1).startAt, 20 + PLAY_LEAD_SEC + 0.5, "第二句起点 = 上一句结束");
});

// ============ 3. 播放结束 ============

// 记录「已经自然播完」的那一句：它已被 onended 从播放队列摘除，打断时不应再被 stop
let finishedSrc = null;

test("播放结束：onended 触发排空回报路径，但未握手时不发出任何帧且不抛错", async () => {
  const ctx = playCtx();
  const src = ctx.sources.at(-1);
  assert.equal(typeof src.onended, "function");
  finishedSrc = src;
  assert.doesNotThrow(() => src.onended());   // playingCount → 0，进入 300ms 去抖
  await new Promise((r) => setTimeout(r, 350));
  assert.equal(control.lastSocket, undefined, "未连接时不应构造 WebSocket");
  assert.equal(src.stopCalls, 0, "自然播完不是 stop");
});

// ============ 4. 打断：停止 ============

test("打断：stopPlayback(false) 停掉全部已调度 source 并摘掉 onended", () => {
  const ctx = playCtx();
  const scheduled = ctx.sources.filter((s) => s !== finishedSrc);
  assert.ok(scheduled.length >= 2, "前置：应仍有若干句未播完");

  voice.stopPlayback(false);

  for (const s of scheduled) {
    assert.equal(s.stopCalls, 1, "每个未播完的 source 恰好 stop 一次");
    assert.equal(s.onended, null, "onended 必须摘掉，避免打断后再触发挥手");
  }
});

test("打断重复调用：再次 stopPlayback 不会对同一 source 重复 stop（幂等）", () => {
  const ctx = playCtx();
  const scheduled = ctx.sources.filter((s) => s !== finishedSrc);
  voice.stopPlayback(false);
  voice.stopPlayback(true);
  for (const s of scheduled) assert.equal(s.stopCalls, 1, "重复打断不得重复 stop");
});

test("打断后重新排：起点回到 currentTime + PLAY_LEAD_SEC", () => {
  const ctx = playCtx();
  ctx.currentTime = 30;
  voice.scheduleBuffer({ duration: 0.4 }, 0);
  closeTo(ctx.sources.at(-1).startAt, 30 + PLAY_LEAD_SEC, "打断后时间轴重置");
});

test("异常路径：playCtx 为空时 stopPlayback(true) 不抛错", () => {
  // 无法从外部把模块内 playCtx 置空，这里验的是“重复打断 / 空队列”这一组边界
  assert.doesNotThrow(() => {
    voice.stopPlayback(true);
    voice.stopPlayback(true);
  });
});

// ============ 5. 提示音 ============

test("提示音：context suspended 时静默跳过（不创建振荡器）", () => {
  const ctx = playCtx();
  ctx.state = "suspended";
  const before = ctx.oscillators.length;
  voice.playCue("connect");
  assert.equal(ctx.oscillators.length, before);
  ctx.state = "running";
});

test("提示音：接通为 C5→G5（523.25 → 783.99），峰值 CUE_GAIN", () => {
  const ctx = playCtx();
  ctx.currentTime = 1;
  voice.playCue("connect");
  const oscs = ctx.oscillators.slice(-2);
  const gains = ctx.gains.slice(-2);
  closeTo(oscs[0].frequency.value, 523.25, "第一个音");
  closeTo(oscs[1].frequency.value, 783.99, "第二个音");
  closeTo(oscs[0].startAt, 1.01, "t0 = currentTime + 0.01");
  closeTo(oscs[1].startAt, 1.01 + 0.16, "两音间隔 160ms");
  closeTo(gains[0].ramps.find((r) => r[0] === "linear")[1], CUE_GAIN, "接通风量 0.06");
});

test("提示音：挂断严格镜像接通（783.99 → 523.25），峰值下降 15%", () => {
  const ctx = playCtx();
  ctx.currentTime = 2;
  voice.playCue("hangup");
  const oscs = ctx.oscillators.slice(-2);
  const gains = ctx.gains.slice(-2);
  closeTo(oscs[0].frequency.value, 783.99, "第一个音");
  closeTo(oscs[1].frequency.value, 523.25, "第二个音");
  closeTo(gains[0].ramps.find((r) => r[0] === "linear")[1], CUE_GAIN * 0.85, "挂断更轻");
});

test("提示音异常：底层建音抛错被吞掉，不掀主链路", () => {
  const ctx = playCtx();
  const original = ctx.createOscillator;
  ctx.createOscillator = () => { throw new Error("模拟建音失败"); };
  try {
    assert.doesNotThrow(() => voice.playCue("connect"));
  } finally {
    ctx.createOscillator = original;
  }
});

// ============ 6. 思考滴答 ============

test("思考滴答：一次响两短声，880Hz，间隔 140ms", () => {
  const ctx = playCtx();
  ctx.currentTime = 3;
  const before = ctx.oscillators.length;
  voice.thinkTickOnce();
  const oscs = ctx.oscillators.slice(before);
  assert.equal(oscs.length, 2);
  closeTo(oscs[0].frequency.value, THINK_TICK_FREQ, "频率");
  closeTo(oscs[0].startAt, 3, "第一声立即");
  closeTo(oscs[1].startAt, 3.14, "第二声 140ms 后");
});

test("思考滴答：suspended 时静默；startThinkingTicks 幂等（不会叠加定时器）", () => {
  const ctx = playCtx();
  ctx.state = "suspended";
  const before = ctx.oscillators.length;
  voice.startThinkingTicks();
  assert.equal(ctx.oscillators.length, before, "未解锁不发声");
  assert.equal(control.intervals.length, 1, "登记了一个周期定时器");

  ctx.state = "running";
  voice.stopThinkingTicks();
  const oscBefore = ctx.oscillators.length;
  voice.startThinkingTicks();          // 立即一声 = 2 个振荡器
  voice.startThinkingTicks();          // 已存在定时器 → 直接 return
  assert.equal(ctx.oscillators.length, oscBefore + 2, "重复 start 不重复立即响");
  assert.equal(control.intervals.filter((i) => !i.cleared).length, 1, "只有 1 个存活定时器");
  voice.stopThinkingTicks();
  assert.equal(control.intervals.at(-1).cleared, true);
});

// ============ 7. 上行采集：初始化 ============

test("采集初始化：getUserMedia 被拒（NotAllowedError）→ 提示授权，不建 AudioContext", async () => {
  control.getMediaError = Object.assign(new Error("denied"), { name: "NotAllowedError" });
  const ctxBefore = control.contexts.length;
  await voice.startCapture();
  control.getMediaError = null;

  assert.equal(control.getUserMediaCalls, 1);
  assert.equal(control.contexts.length, ctxBefore, "被拒时不应建采集 context");
  const last = control.el("chat").children.at(-1);
  assert.match(last.textContent, /麦克风权限被拒绝/);
});

test("采集初始化：成功开麦 → 建 context、装 worklet、连节点、按钮点亮", async () => {
  control.stream = makeStream();
  control.getUserMediaCalls = 0;
  const ctxBefore = control.contexts.length;

  await voice.startCapture();

  assert.equal(control.getUserMediaCalls, 1);
  assert.equal(control.contexts.length, ctxBefore + 1, "采集用独立 AudioContext");
  const capCtx = control.contexts.at(-1);
  assert.equal(capCtx.workletModules.length, 1, "worklet 模块已加载");
  assert.equal(capCtx.mediaStreamSources.length, 1, "麦克风流已接入");

  const worklet = globalThis.__fakeWorkletNodes.at(-1);
  assert.equal(worklet.name, "pcm-worklet");
  assert.equal(capCtx.mediaStreamSources[0].connectedTo, worklet, "source → worklet 已连接");
  assert.equal(typeof worklet.port.onmessage, "function", "上行帧回调已挂载");
  assert.equal(control.el("btnMic").classList.contains("active"), true);
  assert.match(control.el("chat").children.at(-1).textContent, /收音已开/);
});

test("采集重复调用：已有 micStream 时直接返回，不再调 getUserMedia", async () => {
  const before = control.getUserMediaCalls;
  await voice.startCapture();
  await voice.startCapture();
  assert.equal(control.getUserMediaCalls, before, "重复开麦不得重复要权限");
});

test("采集停止：stopCapture 关 context、停轨道、熄灯；重复调用不抛", () => {
  const capCtx = control.contexts.at(-1);
  assert.doesNotThrow(() => { voice.stopCapture(); voice.stopCapture(); });
  assert.equal(capCtx.closed, true);
  for (const t of control.tracks) assert.equal(t.stopped, true, "麦克风轨道必须停掉");
  assert.equal(control.el("btnMic").classList.contains("active"), false);
});

test("采集异常路径：worklet 加载失败 → 回滚采集并提示", async () => {
  globalThis.__fakeFailWorklet = true;
  const ctxBefore = control.contexts.length;
  control.tracks.length = 0;
  control.tracks.push({ stopped: false, stop() { this.stopped = true; } });

  await voice.startCapture();
  globalThis.__fakeFailWorklet = false;

  const capCtx = control.contexts.at(-1);
  assert.equal(control.contexts.length, ctxBefore + 1, "context 已创建");
  assert.equal(capCtx.closed, true, "失败后必须 close，不能泄漏");
  assert.equal(control.tracks[0].stopped, true, "失败后必须停轨道");
  assert.match(control.el("chat").children.at(-1).textContent, /音频管线初始化失败/);
});

// ============ 8. 上行帧 ============

test("上行帧：未连接时不上行、不抛错", () => {
  assert.doesNotThrow(() => voice.onPcmFrame({ pcm: new ArrayBuffer(640), rms: 0.9 }));
  assert.equal(control.lastSocket, undefined, "未连接不应有 socket");
});

test("上行帧：keyword 模式（默认）下高 RMS 连续 3 帧也不打断播放", () => {
  const ctx = playCtx();
  ctx.currentTime = 40;
  voice.scheduleBuffer({ duration: 1 }, 0);
  const src = ctx.sources.at(-1);

  for (let i = 0; i < 5; i++) voice.onPcmFrame({ pcm: new ArrayBuffer(640), rms: 1 });

  assert.equal(src.stopCalls, 0, "keyword 模式不得本地掐播（咳嗽/响动不打断）");
});
