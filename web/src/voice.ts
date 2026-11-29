/**
 * 豆包 × 知秋 全双工语音对话 — 浏览器客户端（TypeScript 版）
 * 协议：docs/2026-10-31-全双工语音服务-架构设计.md §五（WS 协议契约 v1）
 *
 * 关键常量（集中说明）：
 *   TARGET_RATE    = 16000        // 上行目标采样率（服务端只吃 16k PCM16）
 *   FRAME_SAMPLES  = 320          // 上行帧长：20ms × 16k = 320 采样（640 字节）
 *   BARGE_NEED_FRAMES = 3         // 本地打断：连续 3 帧（60ms）RMS 超阈值才触发（对齐 spec「持续 60ms」）
 *   BARGE_RMS_FALLBACK = 0.02     // ready.client.barge_in_rms 缺失时的兜底阈值
 *   PLAY_LEAD_SEC  = 0.03         // 下行背靠背调度提前量（秒）
 *   PING_INTERVAL_MS = 20000      // 应用层心跳周期 20s
 *   WS_CLOSE_UNAUTHORIZED = 4401  // 服务端鉴权失败关闭码（fail-closed）
 *
 * 下行两条播放路径（按帧头 mime 自动选，不是开关）：
 *   pcm → 直通：s16le 同步转 Float32，分片采样级首尾相接，零边界伪影（默认）
 *   mp3 → 解码：逐片 decodeAudioData（老路径；兜底环产出 mp3 时自动走它）
 */

import {
  narrowServerEvent,
  buildHello,
  outboundAllowed,
  newConnectionClock,
  startTurn,
  playbackDoneAllowed,
  parseDownlinkFrame,
  historyWindow,
  MediaAssembler,
  PingWatch,
  ReconnectChain,
  adoptSessionId,
  type ServerEvent,
  type ReadyEvent,
  type HistoryEntry,
  type ClientMsg,
  type OutboundKind,
  type MediaHeader,
  type ConnectFailure,
} from "./protocol.js";
import { requestTicket, SocketOwner, TokenStore } from "./transport.js";
import { StreamThrottle, TypingReveal, isNearBottom, reconnectDelayMs } from "./stream.js";
// C/D：连接生命周期裁决（ready 超时、CONNECTING 悬空）抽在 link.ts，Node 单测可覆盖
import { decideConnect, ReadyWatch, READY_TIMEOUT_MS, type LinkState } from "./link.js";
// 逐句字幕定位（纯函数，Node 单测覆盖）
import { locateSentenceRange } from "./subtitle.js";

"use strict";


// ============ 协议常量（见文件头注释） ============
const TARGET_RATE = 16000;
const FRAME_SAMPLES = 320;
const BARGE_NEED_FRAMES = 3;
const BARGE_RMS_FALLBACK = 0.02;
const PLAY_LEAD_SEC = 0.03;
const PING_INTERVAL_MS = 20000;
const WS_CLOSE_UNAUTHORIZED = 4401;
const PLAYBACK_DONE_DEBOUNCE_MS = 100;  // 排空 → 回报 playback_done 的去抖窗（只合并抖动，不承担判定）

// ============ 全局状态 ============
let ws: WebSocket | null = null;
let connected = false;
let helloDone = false;                  // A3：握手封口，ready 之前除 hello 外一律不发
let currentGen = 0;                     // 打断世代号：audio/interrupt 据此作废旧音频
/** 没拼完的图片/视频分片（key = gen:seq；可被 media_abort 撤桶、超时回收） */
const mediaAssembler = new MediaAssembler();
let bargeRms = BARGE_RMS_FALLBACK;      // energy 模式本地打断阈值（ready 下发）
// 打断模式：keyword=说关键词才打断（客户端不得凭音量掐播，咳嗽不误伤）；
// energy=旧行为，音量超阈值即本地掐播。默认 keyword（与 config.yaml 同默认）。
let bargeMode: "keyword" | "energy" = "keyword";
let pingTimer: ReturnType<typeof setInterval> | null = null;

// B3/B4：自动重连（指数退避、次数可见）；连续 10 次失败就停，等用户手动重连。
const RECONNECT_BASE_MS = 1000;
const RECONNECT_MAX_MS = 30000;
const RECONNECT_MAX_ATTEMPTS = 10;      // 退避到顶约 3 分钟（1+2+4+8+16+30×5）
const WARMING_DEDUPE_MS = 5000;         // B6：重连风暴期「预热中」5s 内同内容只留一条
// 横幅文案：内部枚举名（net/closed/auth）不得直接露给用户
const FAILURE_LABELS: Record<ConnectFailure, string> = {
  auth: "鉴权失败",
  net: "网络异常",
  closed: "连接已断开",
};
let userClosed = false;
let lastWarmingComp: string | null = null;
let lastWarmingAt = 0;
// P0：重连链状态机（次数、退避定时器、失败后是否续链都在 protocol.ts，单测可断言）
const reconnectChain = new ReconnectChain(
  {
    set: (fn, ms) => setTimeout(fn, ms),
    clear: (handle) => clearTimeout(handle as ReturnType<typeof setTimeout>),
  },
  () => {
    // P1：`void connect(true)` 会吞掉 rejection —— 一旦抛就无声停止，链就此熄灭
    connect(true).catch((e) => {
      sysMsg(`重连失败（${(e as Error)?.message || String(e)}）`, true);
      scheduleReconnect("net");
    });
  },
  (attempt) => reconnectDelayMs(attempt, RECONNECT_BASE_MS, RECONNECT_MAX_MS),
  RECONNECT_MAX_ATTEMPTS,
);
// P2：socket 归属 —— 旧连接迟到的 onclose 不得拆掉刚建好的新连接
const socketOwner = new SocketOwner<WebSocket>();
// P2：挂断后不再自动开麦（重连 ready 也不抢麦，用户点了才开）
let callEnded = false;
// P2：pong 超时判定（发 ping 后迟迟不回 → 视为死链，主动断并走重连）
const pingWatch = new PingWatch(PING_INTERVAL_MS);
// P1：ready 前的握手超时守护。socket 变 OPEN 就 arm、收到 ready 就 clear；
// 半开连接（OPEN 但服务端从不发 ready）既没心跳也没 onclose，只能靠它主动断 → 走重连。
const readyWatch = new ReadyWatch(
  {
    set: (fn, ms) => setTimeout(fn, ms),
    clear: (handle) => clearTimeout(handle as ReturnType<typeof setTimeout>),
  },
  READY_TIMEOUT_MS,
  () => {
    const sock = socketOwner.value;
    sysMsg("握手超时：连接未能完成 ready（可能被代理吞掉或后端卡住），正在重连。", true);
    try { sock?.close(); } catch (_e) { /* 已断开的 socket close 抛错无意义 */ }
  },
);

// 上行采集
let micStream: MediaStream | null = null;
let capCtx: AudioContext | null = null; // 采集用 AudioContext
let workletNode: AudioWorkletNode | null = null;
let micEnabled = false;
let bargeStreak = 0;                    // 连续超阈值帧计数

// 下行播放
let playCtx: AudioContext | null = null; // 播放用 AudioContext
let nextPlayTime = 0;                    // 下一句音频的调度起点（背靠背连播）
let liveSources: AudioBufferSourceNode[] = []; // 已调度未播完的 source
let playingCount = 0;                    // 在播/已排队句数（供本地打断判断「正在播放」）
// 播放排空回报：服务端靠它判断「真的播完了」才离开出声期。
// 300ms 去抖防句间空档误报（下一句还在下行途中）。
let playbackDoneTimer: ReturnType<typeof setTimeout> | null = null;
// 二期-4「先暂停后裁决」：服务端判定窗内先冻住播放（AudioContext.suspend 冻结时间轴，
// 已调度的 source 不丢），误判则 resume 从断点接着播，真打断走 stopPlayback 丢弃。
let playbackPaused = false;
// 播放串行链：decodeAudioData 耗时随文件大小变化，并发解码会让小句插队
// （实测：25KB 序文解码慢于 9KB 的「波心」→ 波心抢时间轴先播，诗句乱序）。
// WS 到达序 = 服务端发射序 = 句子序，链式等待 decode 即可保序（mp3 解码仅数十 ms，无感）。
let playChain: Promise<void> = Promise.resolve();
// 流式接收中：本句还有分片没到（last=false 已收、last=true 未收）。
// 期间队列瞬时排空是假象（下一片在途中），不能回报 playback_done。
let streamReceiving = false;
// 权威出声期定界（P1 根治）：收到服务端 turn_final 的世代。只有
// `turnFinalGen === currentGen` 且队列排空，才允许回报 playback_done ——
// 否则 lookahead 句间空档会被当成「播完」，提前打断还在合成剩余句的在途 turn。
// null = 本轮还没收到定界帧（或被打断作废）。
let turnFinalGen: number | null = null;
// 服务端是否支持 turn_final 定界（ready.client.turn_final）。老服务端没有 → 保持旧去抖；
// 新服务端有 → 启用严格门控（必须先收到本轮 turn_final 才允许回报播完）。
let turnFinalCapable = false;

// 思考提示音（thinking 状态轻声滴答，出声/打断/离开 thinking 即停）
let thinkTimer: ReturnType<typeof setInterval> | null = null;
const THINK_TICK_MS = 1100;      // 滴答周期
const THINK_TICK_FREQ = 880;     // Hz
const THINK_TICK_GAIN = 0.04;    // 极轻，不压过人声

// 字幕
let curAiMsg: HTMLDivElement | null = null; // 当前流式 AI 回复气泡 DOM
let curAiText: Text | null = null;          // 气泡里的文本节点（逐字 appendData，不整段重建）

// 逐句字幕（P1-2）：服务端随每句首帧下发原文，音频真正开播时高亮该句。
// 用 CSS Custom Highlight API 上高亮，不拆 DOM —— 拆了会和逐字泵的 appendData 打架。
let subtitleSentences: string[] = [];
let speakingSentence = -1;
// 字幕挂在这一轮的 AI 气泡上：done 之后气泡还留在屏幕上（音可能还没播完），
// 所以不能跟着 curAiMsg 一起在 finalizeAiMsg 里作废。
let subtitleBubble: HTMLDivElement | null = null;
// 「某句开播」的定时器：按音频时间轴起点排，停播必须一起撤（否则打断后还会点亮）
const sentenceTimers = new Set<ReturnType<typeof setTimeout>>();
// B1：delta 先合帧再落 DOM（40ms 一次），长回答不再每个 token 触发整段排版
// B1b：合帧后先进 TypingReveal，由 rAF 逐字吐出 —— 服务端 0.6s 推完一整段时
//      直接落 DOM 会「一块块往外蹦」，这里按稳定速率显示。
const reveal = new TypingReveal();
const deltaThrottle = new StreamThrottle((text) => {
  reveal.push(text);
  pumpReveal();
}, 40);
let revealRaf: number | null = null;
let revealAt = 0;

// ============ DOM ============
function $<T extends HTMLElement = HTMLElement>(id: string): T {
  const el = document.getElementById(id);
  if (!el) throw new Error(`missing element #${id}`);
  return el as T;
}
const chat = $("chat");

// ============ A4：会话恢复（本地台账只服务「刷新续聊」，不做 Web 会话管理） ============
// 定位已定：Web 是产品客户端，不做多会话台账（成本重、优先级低，已列 backlog）。
// 这里只存「一个当前会话」的 session_id + 已发生的轮次，刷新后由服务端 /v1/responses 续上。
const SESSION_STORAGE_KEY = "zhiqiu-session-id";
const CHAT_STORAGE_KEY = "zhiqiu-chat-history";
let sessionId: string | null = null;
let chatLog: HistoryEntry[] = [];

function loadSessionState(): void {
  try { sessionId = localStorage.getItem(SESSION_STORAGE_KEY); } catch (_e) { sessionId = null; }
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(CHAT_STORAGE_KEY) || "[]");
    chatLog = Array.isArray(raw) ? historyWindow(raw as HistoryEntry[], 50) : [];
  } catch (_e) { chatLog = []; }
}

function saveSessionState(): void {
  try {
    if (sessionId) localStorage.setItem(SESSION_STORAGE_KEY, sessionId);
    else localStorage.removeItem(SESSION_STORAGE_KEY);
    localStorage.setItem(CHAT_STORAGE_KEY, JSON.stringify(historyWindow(chatLog, 50)));
  } catch (_e) { /* 隐私模式/配额满：续聊失效，不影响本次对话 */ }
}

function appendChat(role: "user" | "assistant", content: string): void {
  const text = content.trim();
  if (!text) return;
  chatLog.push({ role, content: text });
  saveSessionState();
}

function clearChatStore(): void {
  sessionId = null;
  chatLog = [];
  saveSessionState();
}

/** 刷新后先把本地已确认的轮次画回来（不含未定稿的流式气泡）。 */
function restoreChatUi(): void {
  for (const m of chatLog) {
    if (m.role === "user") {
      addUserMsg(m.content);
    } else {
      const div = document.createElement("div");
      div.className = "msg ai";
      div.textContent = m.content;
      chat.appendChild(div);
    }
  }
}


// webkit 前缀兜底（旧 Safari）
const AudioContextCtor: typeof AudioContext =
  window.AudioContext ??
  (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;

// ============ UI 辅助 ============
/** B2：只有用户在底部附近才自动滚；上翻阅读时新内容不把他拽回来。
 *  逐帧缓动贴底（不是每次硬赋 scrollTop = scrollHeight）——后者在流式落字时
 *  会一帧一跳，观感就是「滚动条被猛地往上顶」。 */
let scrollRaf: number | null = null;
let lastScrollTop = 0;

function followBottom(): void {
  if (!isNearBottom(chat, 96)) return;   // 用户上翻看历史 → 不抢
  if (scrollRaf === null) {
    lastScrollTop = chat.scrollTop;
    scrollRaf = requestAnimationFrame(scrollStep);
  }
}

function scrollStep(): void {
  scrollRaf = null;
  if (!isNearBottom(chat, 96)) return;
  // 上翻检测：位置比上一帧还小 = 用户手动往上滑，立即让路
  if (chat.scrollTop < lastScrollTop - 2) return;
  const target = chat.scrollHeight - chat.clientHeight;
  const delta = target - chat.scrollTop;
  if (delta <= 0) return;
  chat.scrollTop += Math.min(delta, Math.max(2, delta * 0.3));
  lastScrollTop = chat.scrollTop;
  if (target - chat.scrollTop > 0.5) scrollRaf = requestAnimationFrame(scrollStep);
}

function sysMsg(text: string, isErr = false): void {
  const div = document.createElement("div");
  div.className = isErr ? "msg err" : "msg sys";
  div.textContent = text;
  chat.appendChild(div);
  followBottom();
}
let partialUser: HTMLDivElement | null = null;

function addUserMsg(text: string): void {
  const div = document.createElement("div");
  div.className = "msg user";
  div.textContent = text;
  chat.appendChild(div);
  followBottom();
}

/** 边说边出：同一条用户气泡原地改字，定稿后才算一条正式消息。 */
function showPartialUser(text: string): void {
  if (!partialUser) {
    partialUser = document.createElement("div");
    partialUser.className = "msg user";
    chat.appendChild(partialUser);
  }
  partialUser.textContent = text;
  followBottom();
}

function commitUser(text: string): void {
  if (!text) {
    partialUser?.remove();
    partialUser = null;
    return;
  }
  appendChat("user", text);
  if (partialUser) {
    partialUser.textContent = text;
    partialUser = null;
    return;
  }
  addUserMsg(text);
}
function ensureAiMsg(): HTMLDivElement {
  if (!curAiMsg) {
    curAiMsg = document.createElement("div");
    curAiMsg.className = "msg ai streaming";
    curAiText = document.createTextNode("");
    curAiMsg.appendChild(curAiText);
    chat.appendChild(curAiMsg);
    // 新气泡 = 新一截正文：旧句原文与高亮都不再属于它（插图把一轮切成两段时会走到这）
    subtitleBubble = curAiMsg;
    subtitleSentences = [];
    speakingSentence = -1;
    clearSubtitleHighlight();
  }
  followBottom();
  return curAiMsg;
}

/** 往当前气泡追加已该显示的字（文本节点 appendData，避免整段重建排版）。 */
function appendAiText(text: string): void {
  if (!text) return;
  ensureAiMsg();
  curAiText!.appendData(text);
}

/** 逐句字幕：记下第 i 句原文（乱序/重复下发都按句号归位）。 */
function markSentenceText(i: number, text: string): void {
  if (i < 0 || !text) return;
  while (subtitleSentences.length <= i) subtitleSentences.push("");
  subtitleSentences[i] = text;
  refreshSubtitleHighlight();
}

/** 某句真正开播（-1 = 本轮播完）：只改高亮，不动正文。 */
function setSpeakingSentence(i: number, gen?: number): void {
  if (gen !== undefined && gen < currentGen) return;  // 旧世代的尾巴不许点亮新气泡
  if (i === speakingSentence) return;
  speakingSentence = i;
  refreshSubtitleHighlight();
}

/** CSS.highlights 运行时是 Map，但 TS 的 lib.dom 只声明了 forEach —— 这里收口成 Map。 */
function highlightRegistry(): Map<string, Highlight> | null {
  if (typeof CSS === "undefined" || !CSS.highlights) return null;
  return CSS.highlights as unknown as Map<string, Highlight>;
}

function clearSubtitleHighlight(): void {
  highlightRegistry()?.delete("speaking");
}

/** 高亮要挂在哪个文本节点上：流式期是逐字泵的节点，done 之后是定稿气泡的首个文本节点。 */
function subtitleTextNode(): Text | null {
  const live = curAiText ?? (subtitleBubble?.firstChild as Text | null);
  return live && live.nodeType === 3 ? live : null;
}

/**
 * 用 CSS Custom Highlight API 给「正在念的那句」加底色。
 * 不支持的浏览器直接跳过（字幕照常显示，只是没有高亮），不报错。
 */
function refreshSubtitleHighlight(): void {
  const registry = highlightRegistry();
  if (!registry) return;
  registry.delete("speaking");
  const node = subtitleTextNode();
  if (!node || speakingSentence < 0) return;
  const range = locateSentenceRange(node.data, subtitleSentences, speakingSentence);
  if (!range) return;
  const r = document.createRange();
  r.setStart(node, range.start);
  r.setEnd(node, range.end);
  registry.set("speaking", new Highlight(r));
}

/** rAF 驱动的逐字吐出：每次取「按经过时间该显示的字数」，吐完还有就继续排帧。 */
function pumpReveal(): void {
  if (revealRaf !== null) return;
  revealAt = performance.now();
  revealRaf = requestAnimationFrame(revealStep);
}

function revealStep(now: number): void {
  revealRaf = null;
  const chunk = reveal.take(now - revealAt);
  revealAt = now;
  if (chunk) {
    appendAiText(chunk);
    followBottom();
  }
  if (reveal.pendingLength > 0) revealRaf = requestAnimationFrame(revealStep);
}

/** 停掉逐字泵（收尾/打断/断线都要调，残留 rAF 不得把旧字吐到新气泡）。 */
function stopReveal(): void {
  if (revealRaf !== null) { cancelAnimationFrame(revealRaf); revealRaf = null; }
}

function finalizeAiMsg(): void {
  stopReveal();
  reveal.clear();
  if (curAiMsg) { curAiMsg.classList.remove("streaming"); }
  curAiMsg = null;
  curAiText = null;
}

/** 一轮真正结束：先把节流尾帧 flush 掉，再把已显示的 AI 文本落进本地台账。
 *  done 带 display_text 时先按它重排气泡（只改屏幕）；台账仍存原文 text，
 *  避免折行后的 `\n\n` 混进下一轮 hello 的 history。 */
function finishAiTurn(rawText?: string, displayText?: string): void {
  deltaThrottle.flush();
  stopReveal();
  const rest = reveal.flush();
  if (rest) appendAiText(rest);
  if (curAiMsg && displayText) {
    curAiMsg.textContent = displayText;
    curAiText = null;               // textContent 赋值会重建子节点
    followBottom();
  }
  if (curAiMsg) appendChat("assistant", rawText !== undefined ? rawText : (curAiMsg.textContent || ""));
  finalizeAiMsg();
}

/** 回复中途插进图片/视频：先把当前文字气泡定稿，下一截字排在图后面。 */
function showInboundMedia(kind: "image" | "video", mime: string, name: string, bytes: Uint8Array): void {
  deltaThrottle.flush();
  stopReveal();
  const rest = reveal.flush();
  if (rest) appendAiText(rest);
  finalizeAiMsg();
  const div = document.createElement("div");
  div.className = "msg ai media";
  const raw = bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength) as ArrayBuffer;
  const url = URL.createObjectURL(new Blob([raw], { type: mime || (kind === "video" ? "video/mp4" : "image/jpeg") }));
  if (kind === "video") {
    const v = document.createElement("video");
    v.controls = true;
    v.playsInline = true;
    v.src = url;
    div.appendChild(v);
  } else {
    const img = document.createElement("img");
    img.src = url;
    img.alt = name || "图片";
    div.appendChild(img);
  }
  chat.appendChild(div);
  followBottom();
}

function pushMedia(header: MediaHeader, payload: ArrayBuffer): { kind: "image" | "video"; mime: string; name: string; bytes: Uint8Array } | null {
  return mediaAssembler.push(header, payload);
}
function showBanner(text: string): void {
  const b = $("banner");
  if (text) { b.textContent = text; b.classList.add("show"); }
  else { b.classList.remove("show"); }
}

const STATE_MAP: Record<string, [string, string]> = {
  idle:         ["待机",   "var(--dim)"],
  listening:    ["聆听中", "var(--green)"],
  transcribing: ["转写中", "var(--yellow)"],
  thinking:     ["思考中", "var(--purple)"],
  speaking:     ["说话中", "var(--accent)"],
};
function setState(v: string): void {
  const [label, color] = STATE_MAP[v] || [v, "var(--dim)"];
  $("stateDot").style.background = color;
  $("stateDot").style.color = color;
  $("stateText").textContent = label;
}

// ============ 连接 ============
// A1：长期 token 不进 URL（BRD 硬规矩）。浏览器 WS 不能设 Authorization 头，
// 故先 POST /api/ws-ticket 用 Bearer 换一张单次 ticket，再带 ?ticket= 建链。
const TOKEN_STORAGE_KEY = "zhiqiu-ws-token";

const tokenStore = new TokenStore(
  TOKEN_STORAGE_KEY,
  (() => { try { return window.sessionStorage; } catch (_e) { return null; } })(),
);
function storedToken(): string { return tokenStore.load(); }
function saveToken(token: string): void { tokenStore.save(token); }

function wsUrl(ticket: string): string {
  const proto = location.protocol === "https:" ? "wss" : "ws";
  // 连本页同 host 的 /ws（服务端同端口托管静态页与 WS）；URL 里只有一次性 ticket
  return `${proto}://${location.host}/ws?ticket=${encodeURIComponent(ticket)}`;
}

let connecting = false;

/** 退避链的下一轮（含兜底的 rejection 收口：任何同步/异步抛错都不许让链无声停止）。 */
function scheduleReconnect(kind: ConnectFailure): void {
  if (userClosed) {
    reconnectChain.cancel();
    return;
  }
  const plan = reconnectChain.onFailure(kind);
  if (!plan.scheduled) {
    // auth 已在别处收口；这里只处理「10 次退避用完」：停链，等用户手动点连接
    if (kind !== "auth" && reconnectChain.exhausted) {
      userClosed = true;
      $("stateText").textContent = "已断线 · 自动重连已停止";
      showBanner("自动重连已停止（连续 10 次失败）：请点「连接」手动重试。");
      sysMsg("自动重连已停止：请手动重试。", true);
    }
    return;
  }
  const sec = Math.round(plan.delayMs / 1000);
  $("stateText").textContent = `已断线 · 第 ${plan.attempt} 次重连（${sec}s 后）`;
  // 横幅给人看：不得把内部枚举名（net/closed）直接漏给用户
  showBanner(`连接中断（${FAILURE_LABELS[kind]}）：第 ${plan.attempt} 次重连将在 ${sec}s 后开始…`);
  sysMsg(`自动重连：第 ${plan.attempt} 次，${sec}s 后开始。`, true);
}

/** 当前 socket 对建链裁决的观感（OPEN 但没 ready 与真正接通必须分开）。 */
function linkState(): LinkState {
  if (!ws) return "none";
  if (ws.readyState === WebSocket.CONNECTING) return "connecting";
  if (ws.readyState !== WebSocket.OPEN) return "none";
  return connected ? "connected" : "open-pending-ready";
}

/** B5：挂断 = 停麦 + 停播（含排队/在途）+ 取消在途轮；连接保持，可再次开麦续接。 */
function hangup(): void {
  if (!connected) {
    sysMsg("当前不在通话中。");
    return;
  }
  stopCapture();
  stopPlayback(true);
  finishAiTurn();
  sendJson({ type: "input.barge_in" });    // 通知服务端取消在途轮次
  callEnded = true;                  // P2：挂断态——之后 onReady 不得自动抢麦
  setState("idle");
  $("stateText").textContent = "通话已结束";
  $<HTMLButtonElement>("btnHangup").disabled = true;
  sysMsg("已挂断：停麦、停播、取消在途轮；连接保持，可再次开麦继续。");
}

async function connect(auto = false): Promise<void> {
  if (!auto) {
    userClosed = false;                 // 用户主动连接 = 解除「不再重连」
    callEnded = false;                  // 主动连接 = 重新开始通话（ready 后可自动开麦）
    reconnectChain.onConnected();       // 退避计数归零 + 撤掉在途定时器
  }
  // P1：不再「有 socket 就 silent return」——那样会把这次重试吞掉，定时器不再存在，
  // 重连链就此熄灭（UI 停在「已断线 · 第 N 次重连」）。挂着但没产出的连接 → 自动链排下一轮。
  if (connecting) {
    if (auto) scheduleReconnect("net");
    return;
  }
  const decision = decideConnect(linkState());
  if (decision !== "proceed") {
    if (auto && decision === "schedule") scheduleReconnect("net");
    return;
  }
  // 点击栈内先解锁播放用 AudioContext：onReady 是 WS 异步回调，届时再 resume 会被自动播放策略挡掉。
  // P1：同步抛（AudioContext 构造失败/被策略拦）不得掀掉整条建链链，记一条即可
  try {
    ensurePlayCtx();
  } catch (e) {
    sysMsg(`播放器初始化失败（${(e as Error)?.message || String(e)}）：先继续建链，接通后重试。`, true);
  }
  const token = $<HTMLInputElement>("tokenInput").value.trim();
  connecting = true;
  let ticket: string;
  try {
    // P1-4：换票失败按 auth / net 分开处理 —— auth 是确定性失败，重连一万次也没用
    const r = await requestTicket(fetch, token);
    if (!r.ok && r.reason === "auth") {
      userClosed = true;
      reconnectChain.onFailure("auth");     // 链自身认 auth = 终止（不再是没人用的死参数）
      sysMsg("鉴权失败：token 缺失或错误，已停止重试。", true);
      showBanner("鉴权失败，已停止重试（请在下方填入正确 token 后点「连接」）。");
      return;
    }
    if (!r.ok) {
      // net 是临时故障（服务端重启的 502 也算）：自动链必须继续退避，不能一次性熄灭
      sysMsg(`获取连接票据失败（${r.detail}）：${auto ? "将继续退避重连。" : "请检查后手动重试。"}`, true);
      if (auto) scheduleReconnect("net");
      return;
    }
    ticket = r.ticket;
  } finally {
    connecting = false;
  }
  saveToken(token);
  helloDone = false;
  let sock: WebSocket;
  try {
    sock = new WebSocket(wsUrl(ticket));
  } catch (e) {
    // new WebSocket 同步抛（如 SecurityError / 混合内容被拦）时既不走 onclose 也不排重连：
    // 按 net 处理，自动链继续退避（与异步失败同一类缺口）
    const detail = (e as Error)?.message || String(e);
    sysMsg(`无法建立连接（${detail}）：${auto ? "将继续退避重连。" : "请检查后手动重试。"}`, true);
    if (auto) scheduleReconnect("net");
    return;
  }
  ws = sock;
  socketOwner.adopt(sock);              // P2：之后所有回调先认归属，旧连接迟到的一律无视
  sock.binaryType = "arraybuffer";
  // A2：每次建链 gen 必须归零 —— 复用旧 gen 会把新会话的首段音频当旧世代丢弃。
  const clock = newConnectionClock();
  currentGen = clock.gen;
  turnFinalGen = clock.turnFinalGen;
  streamReceiving = clock.streamReceiving;
  turnFinalCapable = clock.turnFinalCapable;   // P2：能力位也随连接复位
  mediaAssembler.clear();

  sock.onopen = () => {
    if (!socketOwner.isCurrent(sock)) return;
    // P1：socket 一旦 OPEN 就起「等 ready」的计时。服务端/代理不发 ready 时，
    // 既不会 onclose 也没心跳（ping 只在 ready 后启动）→ 只能由它把半开连接判掉。
    readyWatch.arm();
    // 首个必发消息：协商协议版本、可接受的下行音频格式，以及 A4 会话恢复字段
    sock.send(JSON.stringify(buildHello({ sessionId, history: chatLog })));
  };
  sock.onmessage = (ev: MessageEvent) => {
    if (!socketOwner.isCurrent(sock)) return;
    if (typeof ev.data === "string") {
      let raw: unknown;
      try {
        raw = JSON.parse(ev.data);
      } catch (_e) {
        sysMsg("收到非法 JSON 帧，已忽略。", true);   // P2：坏帧不得掀掉整条连接
        return;
      }
      handleJson(raw);
    } else {
      handleAudioFrame(ev.data as ArrayBuffer);
    }
  };
  sock.onclose = (ev: CloseEvent) => {
    // P2：旧 socket 迟到的 onclose 不得拆掉刚建好的新连接
    if (!socketOwner.release(sock)) return;
    ws = null;
    readyWatch.clear();                 // 连接已经结束，握手计时必须撤（否则会误杀下一轮）
    const wasReady = connected; // 只有真正接通过的连接结束才算「挂断」，鉴权失败不播
    connected = false;
    stopPing();
    setState("idle");
    $("stateText").textContent = "已断线";
    if (ev.code === WS_CLOSE_UNAUTHORIZED) {
      userClosed = true;                // 鉴权是确定性失败，重试不会变好
      reconnectChain.onFailure("auth");
      sysMsg("鉴权失败（4401）：请检查 token 是否正确。", true);
      showBanner("鉴权失败：token 缺失或错误。");
    } else if (ev.code !== 1000) {
      sysMsg(`连接已关闭（code=${ev.code}）。`, true);
    }
    teardownSessionUi();
    if (wasReady) playCue("hangup");
    // B4：非用户主动结束 → 自动重连（1/2/4/8/16/30s 退避，连续 10 次失败停链）
    // 三条失败路径（ready 手超时 / 心跳判死 / 网络断）都先 close 再由 onclose 收口：
    // 续链只允许在这里排一次，别在各自分支另排定时器（重复排程会让退避跳档）。
    if (!userClosed && ev.code !== WS_CLOSE_UNAUTHORIZED) scheduleReconnect("closed");
  };
  sock.onerror = () => {
    if (!socketOwner.isCurrent(sock)) return;
    // P1：onerror 必须纳入判定。有的实现只报 error 不给 onclose（半开连接），
    // 光打日志会让链悬空；这里主动 close，统一由 onclose 收口续链（不重复排定时器）。
    sysMsg("WebSocket 连接出错。", true);
    try { sock.close(); } catch (_e) { /* 已关闭时 close 是 no-op */ }
  };
}

function teardownSessionUi(): void {
  helloDone = false;
  stopCapture();
  stopPlayback(true);
  playChain = Promise.resolve(); // 断线后重连不背旧链
  finishAiTurn();                  // 断线也把已显示半句记账，别让刷新丢最后一句
  deltaThrottle.clear();           // 任何残留帧不得吐到下一条连接
  currentGen = 0;
  mediaAssembler.clear();
  bargeRms = BARGE_RMS_FALLBACK;
  $("meta").textContent = "";
  showBanner("");
  $<HTMLButtonElement>("btnConnect").disabled = false;
  $<HTMLButtonElement>("btnBarge").disabled = true;
  $<HTMLButtonElement>("btnReset").disabled = true;
  $<HTMLButtonElement>("btnMic").disabled = true;
  $<HTMLButtonElement>("btnHangup").disabled = true;
  $("btnMic").textContent = "收音开关";
  $("btnMic").classList.remove("active");
  $("btnReconnect").style.display = "";
}

function onReady(msg: ReadyEvent): void {
  connected = true;
  helloDone = true;                       // A3：握手完成，之后才允许 ping / 上行音频
  readyWatch.clear();                     // P1：ready 到了，握手超时计时作废
  reconnectChain.onConnected();           // B4：连上就清零退避计数
  // B6：ASR 预热失败 ≠ 预热中，状态机只会空转，必须红字挑明（别让用户以为「说话没反应」）
  if (msg.asr?.state === "failed") {
    sysMsg("语音识别不可用（服务端 ASR 预热失败）：说话不会被识别，请重启语音服务。", true);
  }
  // A4：记住服务端分配的会话 id，下次刷新/重连带回去续上下文
  if (typeof msg.session_id === "string" && msg.session_id) {
    sessionId = msg.session_id;
    saveSessionState();
  }
  // 下发打断模式/阈值/帧长，客户端保持 dumb（策略全在服务端 config）
  if (msg.client) {
    if (typeof msg.client.barge_mode === "string") {
      bargeMode = msg.client.barge_mode === "energy" ? "energy" : "keyword";
    }
    if (typeof msg.client.barge_in_rms === "number") {
      bargeRms = msg.client.barge_in_rms;
    }
    // P1 根治能力位：服务端是否发 turn_final 定界帧。有 → 启用严格门控。
    turnFinalCapable = msg.client.turn_final === true;
  }
  const parts = [`session=${msg.session_id || "-"}`];
  if (msg.asr) parts.push(`asr:${msg.asr.state || "?"}`);
  if (msg.llm) parts.push(`llm:${msg.llm.provider || "?"}/${msg.llm.model || "?"}`);
  if (msg.tts) parts.push(`tts:${(msg.tts.chain || []).join(",") || "?"}`);
  $("meta").textContent = parts.join(" · ");
  sysMsg(`已连接（protocol=${msg.protocol}）。`);
  playCue("connect");
  setState("idle");
  showBanner("");
  $<HTMLButtonElement>("btnConnect").disabled = true;
  $<HTMLButtonElement>("btnBarge").disabled = false;
  $<HTMLButtonElement>("btnReset").disabled = false;
  $<HTMLButtonElement>("btnMic").disabled = false;
  $<HTMLButtonElement>("btnHangup").disabled = false;
  $("btnReconnect").style.display = "none";
  startPing();
  // P2：挂断态下不得自动开麦（重连后 ready 也不抢麦，用户点「收音开关」才开）
  if (!callEnded) void startCapture();
}

// ============ S→C JSON 事件（spec §5.2 逐字段对齐） ============
function handleJson(raw: unknown): void {
  const msg = narrowServerEvent(raw);
  if (!msg) return;
  switch (msg.type) {
    case "session.ready":
      onReady(msg);
      break;
    case "session.warming":
      // B6：重连风暴期同一组件的「预热中」5s 内只留一条，别刷屏
      {
        const comp = msg.component || "asr";
        const now = Date.now();
        if (comp !== lastWarmingComp || now - lastWarmingAt > WARMING_DEDUPE_MS) {
          lastWarmingComp = comp;
          lastWarmingAt = now;
          showBanner(`预热中：${comp}，期间语音不入识别…`);
        }
      }
      break;
    case "session.state":
      setState(msg.v);
      // reset 换代：服务端此刻换了键，必须当场采纳并落盘；不采纳则下次刷新/重连仍带旧键，
      // 又接回旧 conversation（reset 被静默撤回）。未下发时保持本地键不变。
      {
        const next = adoptSessionId(sessionId, msg.session_id);
        if (next !== sessionId) {
          sessionId = next;
          saveSessionState();
        }
      }
      if (msg.v === "thinking") startThinkingTicks(); // 思考期轻声滴答反馈
      else stopThinkingTicks();
      if (msg.v !== "speaking") showBanner(""); // 状态机开始推进即视为预热结束，清掉横幅
      break;
    case "input.transcript":
      if (msg.final === false) {
        if (msg.text) showPartialUser(msg.text);
        break;
      }
      // P2：新轮开始 → 上一轮的 turn_final 与分片态作废（否则 playback_done 会拿旧世代放行）
      {
        const g = startTurn({ turnFinalGen, streamReceiving });
        turnFinalGen = g.turnFinalGen;
        streamReceiving = g.streamReceiving;
      }
      commitUser(msg.text || "");
      finishAiTurn();
      break;
    case "response.text.delta":
      // 文字一开始回流 = 已有可见反馈，思考滴答到此为止（用户要的时机：
      // 只在等返回期间响，返回开始就不该再嘀）
      stopThinkingTicks();
      deltaThrottle.push(msg.text || "");
      break;
    case "response.audio.sentence":
      // 逐句字幕：先记下这一句的原文（正文可能还没吐到），开播时再点亮
      markSentenceText(msg.i, msg.text || "");
      break;
    case "response.audio.pause":
      // 二期-4：出声期听到人声先冻住播放（缓冲/时间轴都保留），等裁决。
      console.info(`[voice] 暂停播放 gen=${msg.gen}（等待裁决）`);
      cancelPlaybackDone();
      playbackPaused = true;
      if (playCtx && playCtx.state === "running") void playCtx.suspend();
      break;
    case "response.audio.resume":
      // 误判：从断点接着播（suspend 冻结了时间轴，已调度的 source 原地续播）。
      console.info(`[voice] 恢复播放 gen=${msg.gen}`);
      playbackPaused = false;
      if (playCtx && playCtx.state === "suspended") void playCtx.resume();
      schedulePlaybackDone();
      break;
    case "response.interrupt":
      // 服务端打断生效：更新 gen，停播并丢弃旧世代音频
      console.info(`[voice] 服务端打断 gen=${msg.gen}（已停播）`);
      currentGen = msg.gen;
      turnFinalGen = null;              // 世代已换，旧定界帧作废
      mediaAssembler.clear();
      stopThinkingTicks();               // 双保险：任何终态事件都停滴答
      stopPlayback(false);               // 内含解冻 ctx（二期-4 暂停态）
      finishAiTurn();
      break;
    case "response.audio.done":
      // 权威出声期定界：整轮音频下发完毕，之后队列排空才算播完。
      // 旧世代 / 未来世代的帧只抬高不降级（防御）。
      if (typeof msg.gen === "number" && msg.gen >= currentGen) {
        currentGen = Math.max(currentGen, msg.gen);
        turnFinalGen = msg.gen;
      }
      // 事件合流（2026-11-08）：定界帧可能晚于队列排空到达。排空时的定时器检查过一次就没了，
      // 这里必须再排一次，否则「排空早、turn_final 晚」永远不回报，服务端只能等 cap 兜底。
      schedulePlaybackDone();
      break;
    case "response.text.done":
      if (msg.gen !== undefined) currentGen = Math.max(currentGen, msg.gen);
      stopThinkingTicks();               // 服务端漏发 state 时事件侧兜底
      finishAiTurn(msg.text, msg.display_text);
      break;
    case "error":
      stopThinkingTicks();               // 轮异常时服务端状态可能滞留 thinking
      sysMsg(`服务端错误 [${msg.code || "?"}]：${msg.text || ""}`, true);
      if (msg.fatal) {
        userClosed = true;               // B4：确定性失败不再自动重连，等用户处理后手动连
        reconnectChain.cancel();
        showBanner("发生致命错误，连接将被服务端关闭。");
        teardownSessionUi();
        $("stateText").textContent = "已断线（fatal）";
      }
      break;
    case "response.media.abort":
      // P1-3：服务端撤回在途媒体 → 丢掉 gen:seq 的拼装桶（半截图不得再拼出来）
      if (typeof msg.gen === "number" && typeof msg.seq === "number") {
        mediaAssembler.abort(msg.gen, msg.seq);
      }
      break;
    case "pong":
      pingWatch.onPong();               // 心跳有回音，死链判定清零
      break; // 心跳应答，静默
  }
}

// ============ S→C 二进制帧 ============
// 帧格式解析收敛到 protocol.ts::parseDownlinkFrame（A6：头字段单一实现 + 坏帧不掀连接）
function handleAudioFrame(buf: ArrayBuffer): void {
  const parsed = parseDownlinkFrame(buf);
  if (!parsed) return;
  const { header, payload } = parsed;
  if (header.type === "image" || header.type === "video") {
    if (header.gen < currentGen) return;
    const done = pushMedia({
      type: header.type,
      gen: header.gen,
      seq: header.seq,
      mime: header.mime,
      name: header.name,
      part: header.part,
      last: header.last,
    }, payload);
    if (done) showInboundMedia(done.kind, done.mime, done.name, done.bytes);
    return;
  }
  if (header.type !== "audio") return;
  const gen = header.gen;
  const sentence = header.sentence;
  const mime = header.mime;
  if (gen < currentGen) return;           // 旧世代音频直接丢弃
  stopThinkingTicks();                    // 有音频即离开「纯思考」静默期
  // 分片流：`last === false` 表示本句还有后续，此时不得回报 playback_done
  // （队列瞬时排空不等于播完——下一片还在路上）。
  const isLast = header.last;             // 缺省（老行为）视作整句
  streamReceiving = !isLast;
  const pcm = parsePcmMime(mime || "");
  if (pcm) {
    // pcm 直通：s16le → Float32 是同步的，不必等 decodeAudioData，
    // 因此不进 playChain —— 连串行链那点调度抖动一起消失了。
    playPcmPiece(payload, gen, pcm, sentence);
    return;
  }
  // mp3：串行链保序播放（decode 并发会乱序，见 playChain 注释）
  playChain = playChain.then(() => playAudioPiece(payload, gen, sentence, mime, isLast));
}

// ============ 流式分片播放：能边收边播就边收边播，解码失败则回退整段 ============
// mp3 分片不一定能被单独 decodeAudioData（首片带 ID3 头可以，裸帧流未必）。
// 策略：先逐片播；一旦某片解码失败，就转入「缓冲模式」——后续分片攒着，
// 到本句最后一帧时合并成整段再播。这样既拿到首片低延迟，又不会丢音乱序。
let buffering = false;
const buffered: Uint8Array[] = [];

// ============ PCM 直通播放：不解码，采样级首尾相接 ============
// 为什么服务端默认改发 pcm（2026-10-31 实测拍板，原理见 docs/pitfalls.md）：
// mp3 分片只能逐片 decodeAudioData，而每调一次就是一次全新的解码会话——
// 解码器状态（IMDCT 重叠缓冲）清零，且每片自带 encoder delay / padding 静音，
// 于是每两个分片之间既有静音缝、又有波形跳变的一声 click，
// 听感正是「一字一卡 + 一字一个杂音」。
// pcm 分片是原始 s16le 采样：没有帧结构、没有编码器状态，直接首尾相接即可，
// 段间零间隙零伪影；转换还是同步的，连解码等待都一并省掉了。
interface PcmFormat { rate: number; bits: number; channels: number; }

/** 解析 `audio/pcm;rate=24000;bits=16;ch=1`；非 pcm 返回 null（走老 mp3 路径）。 */
function parsePcmMime(mime: string): PcmFormat | null {
  if (!/^audio\/pcm/.test(mime)) return null;
  const num = (key: string, dflt: number): number => {
    const hit = new RegExp(key + "=(\\d+)").exec(mime);
    return hit ? parseInt(hit[1], 10) : dflt;
  };
  return { rate: num("rate", 24000), bits: num("bits", 16), channels: num("ch", 1) };
}

/** 播一段 pcm 分片：Int16 → Float32 → 排进播放时间轴。同步执行，不进 playChain。 */
function playPcmPiece(arraybuf: ArrayBuffer, gen: number, fmt: PcmFormat, sentence = -1): void {
  if (gen < currentGen) return;
  try {
    if (!playCtx) playCtx = new AudioContextCtor();
    const ctx = playCtx;
    if (!playbackPaused && ctx.state === "suspended") void ctx.resume();
    // 掐掉可能的半个采样（分片理论上恒为偶数，这里纯防御）
    const usable = arraybuf.byteLength - (arraybuf.byteLength % 2);
    if (usable < 2) return;
    const i16 = new Int16Array(arraybuf.slice(0, usable));
    const frames = Math.floor(i16.length / fmt.channels);
    const audioBuf = ctx.createBuffer(fmt.channels, frames, fmt.rate);
    for (let c = 0; c < fmt.channels; c++) {
      const ch = audioBuf.getChannelData(c);
      for (let i = 0, j = c; i < frames; i++, j += fmt.channels) ch[i] = i16[j] / 32768;
    }
    // mp3 路径攒的半截状态作废（一条连接不会混用格式，纯防御）
    buffering = false;
    buffered.length = 0;
    scheduleBuffer(audioBuf, gen, sentence);
  } catch (_e) {
    if (gen >= currentGen) sysMsg("PCM 音频播放失败", true);
  }
}

async function playAudioPiece(arraybuf: ArrayBuffer, gen: number, sentence: number,
                              mime: string, isLast: boolean): Promise<void> {
  if (!buffering) {
    if (await decodeAndPlay(arraybuf, gen, mime, sentence)) return; // 边收边播
    buffering = true;                                    // 解码失败 → 转缓冲
  }
  buffered.push(new Uint8Array(arraybuf.slice(0)));
  if (!isLast) return;
  const merged = concatChunks(buffered.splice(0));
  buffering = false;
  if (merged) {
    const ok = await decodeAndPlay(merged, gen, mime, sentence);
    if (!ok) sysMsg(`音频解码失败（${mime || "audio/mpeg"}）`, true);
  }
}

function concatChunks(parts: Uint8Array[]): ArrayBuffer | null {
  if (!parts.length) return null;
  const total = parts.reduce((n, p) => n + p.length, 0);
  const out = new Uint8Array(total);
  let off = 0;
  for (const p of parts) { out.set(p, off); off += p.length; }
  return out.buffer;
}

/** 解码并播放一段；成功返回 true（失败不报错，交给调用方决定回退） */
async function decodeAndPlay(arraybuf: ArrayBuffer, gen: number, mime: string,
                             sentence = -1): Promise<boolean> {
  try {
    if (!playCtx) playCtx = new AudioContextCtor();
    if (!playbackPaused && playCtx.state === "suspended") await playCtx.resume();
    const audioBuf = await playCtx.decodeAudioData(arraybuf.slice(0));
    if (gen < currentGen) return true; // 解码期间又被打断，作废（不算失败）
    scheduleBuffer(audioBuf, gen, sentence);
    return true;
  } catch (_e) {
    if (gen < currentGen) return true;
    return false;
  }
}

// ============ 下行播放：decodeAudioData + 背靠背调度 ============
/** 把已解码的音频排进播放时间轴（背靠背、句间无缝）；sentence ≥ 0 时在真正出声那一刻点亮字幕。 */
function scheduleBuffer(audioBuf: AudioBuffer, gen: number, sentence = -1): void {
  const ctx = playCtx!;
  const src = ctx.createBufferSource();
  src.buffer = audioBuf;
  src.connect(ctx.destination);
  // 背靠背：起点 = max(现在+提前量, 上一段结束时间)，段间无缝
  const startAt = Math.max(ctx.currentTime + PLAY_LEAD_SEC, nextPlayTime);
  nextPlayTime = startAt + audioBuf.duration;
  if (sentence >= 0) {
    // 入队 ≠ 出声：这一句可能排在两句之后，按音频时间轴的起点延后点亮，
    // 否则长句还没读完高亮就跳到下一句了。
    const timer = setTimeout(() => {
      sentenceTimers.delete(timer);
      setSpeakingSentence(sentence, gen);
    }, Math.max(0, (startAt - ctx.currentTime) * 1000));
    sentenceTimers.add(timer);
  }
  liveSources.push(src);
  playingCount++;
  src.onended = () => {
    liveSources = liveSources.filter(s => s !== src);
    playingCount = Math.max(0, playingCount - 1);
    // 队列排空 → 回报服务端；但流式接收中不算排空（下一片还在路上）。
    // 服务端支持 turn_final 时，还必须已收到本轮 turn_final 才允许回报（P1 根治，
    // 防 lookahead 句间空档误报）；老服务端没有该能力 → 保持旧去抖行为。
    const ready = playingCount === 0 && !streamReceiving;
    const gated = turnFinalCapable ? turnFinalGen === currentGen : true;
    if (ready && gated) schedulePlaybackDone();
  };
  src.start(startAt);
}

// 二期-4：暂停态若还挂着（打断/断连/换轮），必须解冻 ctx，否则后续音频永远不出声。
function resumePausedContext(): void {
  if (!playbackPaused) return;
  playbackPaused = false;
  if (playCtx && playCtx.state === "suspended") void playCtx.resume();
}

// 本地停播：停全部已调度 source、清空播放队列
function stopPlayback(resetClock: boolean): void {
  cancelPlaybackDone();
  resumePausedContext();
  for (const s of liveSources) { try { s.onended = null; s.stop(); } catch (_) { /* 忽略 */ } }
  liveSources = [];
  playingCount = 0;
  // 打断：丢掉半截的分片状态，下一轮从头开始收
  streamReceiving = false;
  buffering = false;
  buffered.length = 0;
  stopThinkingTicks();
  // 停播 = 没有一句在念：未触发的「开播点亮」一并撤掉，高亮同步熄掉，
  // 否则打断后几毫秒里还会把下一句点亮（服务端被打断时不会再给新句）
  for (const t of sentenceTimers) clearTimeout(t);
  sentenceTimers.clear();
  speakingSentence = -1;
  clearSubtitleHighlight();
  if (playCtx) nextPlayTime = playCtx.currentTime + PLAY_LEAD_SEC;
  if (resetClock) nextPlayTime = 0;
}

function cancelPlaybackDone(): void {
  if (playbackDoneTimer !== null) { clearTimeout(playbackDoneTimer); playbackDoneTimer = null; }
}

function schedulePlaybackDone(): void {
  cancelPlaybackDone();
  playbackDoneTimer = setTimeout(() => {
    playbackDoneTimer = null;
    if (playbackPaused) return;   // 暂停中队列「看起来空了」不成立：等 resume 再报
    // A7：队列排空 + 非分片期 + 已收本轮 turn_final，三者同时成立才回报
    if (playbackDoneAllowed({
      playingCount, streamReceiving, turnFinalCapable, turnFinalGen, currentGen,
    })) {
      // 真播完了：字幕高亮跟着熄（不是「没在念还亮着最后一句」）
      speakingSentence = -1;
      clearSubtitleHighlight();
      sendJson({ type: "output.playback_done", gen: currentGen });
      // 上报即消费掉本轮定界：同一 gen 会连续跑多轮，留着旧 turnFinalGen 会让
      // 下一轮「排空但 turn_final 未到」被上一轮放行（与 Android DuplexClock 对齐）。
      turnFinalGen = null;
    }
  }, PLAYBACK_DONE_DEBOUNCE_MS);
}

// ============ 接通 / 挂断提示音（一次性状态反馈，与思考滴答共用 playCtx） ============
// 设计：接通上行 C5→G5、挂断严格镜像下行 G5→C5；避开 880Hz 拨号/报警音区。
// 纯正弦 + 软起音 + 指数衰减，不加入 liveSources（不会被 stopPlayback 误砍）。
// 换音色只改 playCue() 里的 notes/波形，调用点不用动。
const CUE_GAIN = 0.06;
function ensurePlayCtx(): void {
  if (!playCtx) playCtx = new AudioContextCtor();
  if (playCtx.state === "suspended") void playCtx.resume();
}
function cueTone(freq: number, at: number, dur: number, peak: number): void {
  const ctx = playCtx!;
  const osc = ctx.createOscillator();
  const g = ctx.createGain();
  osc.type = "sine";
  osc.frequency.value = freq;
  g.gain.setValueAtTime(0.0001, at);
  g.gain.linearRampToValueAtTime(peak, at + 0.012);
  g.gain.exponentialRampToValueAtTime(0.0001, at + dur);
  osc.connect(g).connect(ctx.destination);
  osc.start(at);
  osc.stop(at + dur + 0.01);
}
function playCue(kind: "connect" | "hangup"): void {
  try {
    ensurePlayCtx();
    if (playCtx!.state === "suspended") return; // 未解锁静默跳过，不阻塞主链路
    const t0 = playCtx!.currentTime + 0.01;
    const notes = kind === "connect" ? [523.25, 783.99] : [783.99, 523.25];
    const peak = kind === "connect" ? CUE_GAIN : CUE_GAIN * 0.85;
    notes.forEach((f, i) => cueTone(f, t0 + i * 0.16, 0.22, peak));
  } catch (_) { /* 提示音失败不影响主链路 */ }
}

// ============ 思考提示音：thinking 期间轻声滴答，让用户知道「活着、在想」 ============
function thinkTickOnce(): void {
  try {
    if (!playCtx) playCtx = new AudioContextCtor();
    if (playCtx.state === "suspended") return; // 未解锁时静默跳过
    const t0 = playCtx.currentTime;
    // 双响「滴滴」：两声短促，间隔 140ms
    for (const off of [0, 0.14]) {
      const osc = playCtx.createOscillator();
      const g = playCtx.createGain();
      osc.frequency.value = THINK_TICK_FREQ;
      osc.type = "sine";
      g.gain.setValueAtTime(0, t0 + off);
      g.gain.linearRampToValueAtTime(THINK_TICK_GAIN, t0 + off + 0.01);
      g.gain.exponentialRampToValueAtTime(0.0001, t0 + off + 0.08);
      osc.connect(g).connect(playCtx.destination);
      osc.start(t0 + off);
      osc.stop(t0 + off + 0.09);
    }
  } catch (_) { /* 提示音失败不影响主链路 */ }
}
function startThinkingTicks(): void {
  if (thinkTimer) return;
  thinkTickOnce(); // 立即一声，不等首个周期
  thinkTimer = setInterval(thinkTickOnce, THINK_TICK_MS);
}
function stopThinkingTicks(): void {
  if (thinkTimer) { clearInterval(thinkTimer); thinkTimer = null; }
}

// ============ 上行采集：getUserMedia → AudioWorklet → 16k PCM16 → 20ms 帧 ============

// Worklet 代码内联（Blob URL），保持单文件。
// 收 Float32 → 线性插值重采样到 16k（context 本身 16k 时直通）→ Int16 PCM
// → 攒够 320 采样（20ms / 640B）postMessage 一帧，并附该帧 RMS 供主线程本地打断判定。
// 注：此字符串运行在独立音频线程（AudioWorkletGlobalScope），不参与本文件的类型检查。
const WORKLET_SRC = `
class PcmWorklet extends AudioWorkletProcessor {
  constructor(opts) {
    super();
    const p = (opts && opts.parameterData) || {};
    this.inRate = p.inRate || sampleRate;
    this.targetRate = 16000;
    this.frameSamples = 320;
    this.buf = [];           // 已重采样的 Int16 暂存（按采样个数）
    this.phase = 0;          // 重采样相位
    this.prev = null;        // 上一输入块最后一样本（跨块插值）
    this.rmsAcc = 0; this.rmsN = 0; // 累计目标域能量的近似（按输入帧块算）
  }
  process(inputs) {
    const input = inputs[0];
    if (!input || !input[0]) return true;
    const ch = input[0]; // Float32 单声道
    // 计算本块 RMS（输入域，打断判定用）
    let sum = 0;
    for (let i = 0; i < ch.length; i++) sum += ch[i] * ch[i];
    const rms = Math.sqrt(sum / ch.length);
    // 重采样到 16k（线性插值；16k 直通时 ratio=1）
    const ratio = this.inRate / this.targetRate;
    const out = [];
    if (ratio === 1) {
      for (let i = 0; i < ch.length; i++) out.push(ch[i]);
    } else {
      const prev = this.prev === null ? ch[0] : this.prev;
      let pos = this.phase;
      while (pos < ch.length - 1) {
        const i = Math.floor(pos);
        const frac = pos - i;
        // pos<1 时跨块插值（用上一块尾样本 prev 与 ch[0]），否则块内线性插值
        out.push(pos < 1 ? prev + (ch[0] - prev) * frac : ch[i] + (ch[i + 1] - ch[i]) * frac);
        pos += ratio;
      }
      this.phase = pos - ch.length;
      this.prev = ch[ch.length - 1];
    }
    // Float32 → Int16，攒帧
    for (let i = 0; i < out.length; i++) {
      let s = Math.max(-1, Math.min(1, out[i]));
      this.buf.push(s < 0 ? s * 0x8000 : s * 0x7FFF);
    }
    while (this.buf.length >= this.frameSamples) {
      const frame = new Int16Array(this.buf.splice(0, this.frameSamples));
      this.port.postMessage({ pcm: frame.buffer, rms }, [frame.buffer]);
    }
    return true;
  }
}
registerProcessor("pcm-worklet", PcmWorklet);
`;

/** Worklet postMessage 上行帧消息 */
interface PcmFrameMsg { pcm: ArrayBuffer; rms: number; }

async function startCapture(): Promise<void> {
  if (micStream) return;
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    showBanner("当前环境不支持麦克风采集：请用 http://127.0.0.1:8320 或 localhost（安全上下文）打开。");
    return;
  }
  try {
    micStream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, sampleRate: TARGET_RATE, echoCancellation: true, noiseSuppression: true }
    });
  } catch (e) {
    const err = e as DOMException;
    if (err && (err.name === "NotAllowedError" || err.name === "SecurityError")) {
      sysMsg("麦克风权限被拒绝：请在浏览器地址栏左侧站点设置里允许麦克风，然后点「重连」。", true);
    } else {
      sysMsg(`麦克风开启失败：${err.message || err.name}`, true);
    }
    return;
  }
  try {
    capCtx = new AudioContextCtor();
    if (capCtx.state === "suspended") await capCtx.resume();
    const blob = new Blob([WORKLET_SRC], { type: "application/javascript" });
    await capCtx.audioWorklet.addModule(URL.createObjectURL(blob));
    const srcNode = capCtx.createMediaStreamSource(micStream);
    workletNode = new AudioWorkletNode(capCtx, "pcm-worklet", {
      numberOfInputs: 1, numberOfOutputs: 0,
      processorOptions: { inRate: capCtx.sampleRate }
    });
    workletNode.port.onmessage = (ev: MessageEvent<PcmFrameMsg>) => onPcmFrame(ev.data);
    srcNode.connect(workletNode);
    micEnabled = true;
    $("btnMic").classList.add("active");
    if (connected) $<HTMLButtonElement>("btnHangup").disabled = false;
    sysMsg(`收音已开（context=${capCtx.sampleRate}Hz → 16kHz）。`);
  } catch (e) {
    sysMsg(`音频管线初始化失败：${(e as Error).message}`, true);
    stopCapture();
  }
}

// 每 20ms 一帧：上行发送 + 本地打断判定（第一道保险）
function onPcmFrame({ pcm, rms }: PcmFrameMsg): void {
  if (connected && helloDone && ws && ws.readyState === WebSocket.OPEN && micEnabled) {
    ws.send(pcm); // 裸 PCM16 LE / 16k / 单声道，无包头
  }
  // energy 模式才有本地 RMS 打断：连续 ≥3 帧超阈值且正在播放 → 立即本地停播。
  // keyword 模式一律不动（咳嗽/响动不得掐播，等服务端转写判关键词后发 interrupt）。
  if (bargeMode === "energy" && rms >= bargeRms) {
    bargeStreak++;
    if (bargeStreak >= BARGE_NEED_FRAMES && playingCount > 0) {
      stopPlayback(false);
      sendJson({ type: "input.barge_in" });
      finishAiTurn();
      bargeStreak = 0;
    }
  } else {
    bargeStreak = 0;
  }
}

function stopCapture(): void {
  micEnabled = false;
  bargeStreak = 0;
  if (workletNode) { try { workletNode.disconnect(); } catch (_) { /* 忽略 */ } workletNode = null; }
  if (capCtx) { try { void capCtx.close(); } catch (_) { /* 忽略 */ } capCtx = null; }
  if (micStream) { for (const t of micStream.getTracks()) t.stop(); micStream = null; }
  $("btnMic").classList.remove("active");
}

function toggleMic(): void {
  if (micEnabled) {
    stopCapture();
    sysMsg("收音已关。");
  } else {
    void startCapture();
  }
}

// ============ 发送与心跳 ============
function sendJson(obj: ClientMsg): void {
  const kind = obj.type as OutboundKind;
  // A3：ready 之前除 hello 外一律不发（否则服务端按协议先于握手丢弃/误判）
  if (!outboundAllowed(kind, helloDone)) {
    console.warn(`握手未完成，丢弃 ${kind}`);
    return;
  }
  if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(obj));
}
function startPing(): void {
  stopPing();
  pingTimer = setInterval(() => {
    // P2：满 2 个心跳周期（40s）没等到 pong → 判死链，主动断开走重连。
    // 半开连接（服务端/网络静默掉线）不会触发 onclose，只能靠这里兜底。
    if (pingWatch.onTick(Date.now()) === "dead") {
      stopPing();                       // 判死后必须停 interval：否则每周期都会重复告警/重复 close
      sysMsg("心跳超时：连接疑似已成死链，正在重连。", true);
      const sock = socketOwner.value;
      try { sock?.close(); } catch (_e) { /* 已关闭时 close 是 no-op */ }
      return;
    }
    sendJson({ type: "ping", ts: Date.now() });
  }, PING_INTERVAL_MS);
}
function stopPing(): void {
  pingWatch.reset();
  if (pingTimer) { clearInterval(pingTimer); pingTimer = null; }
}

// ============ 按钮 ============
$("btnConnect").onclick = () => { void connect().catch((e) => sysMsg(`连接失败：${e}`, true)); };
$("btnReconnect").onclick = () => { void connect().catch((e) => sysMsg(`连接失败：${e}`, true)); };
$("btnBarge").onclick = () => {
  stopPlayback(false);
  finishAiTurn();
  sendJson({ type: "input.barge_in" });
};
$("btnReset").onclick = () => {
  stopPlayback(true);
  finishAiTurn();
  sendJson({ type: "session.reset" });
  // P1-5：reset = 清空整轮上下文 —— 本地台账与 DOM 必须一起清，否则页面还挂着旧对话
  clearChatStore();
  chat.replaceChildren();
  partialUser = null;
  stopReveal();
  reveal.clear();
  curAiMsg = null;
  curAiText = null;
  subtitleBubble = null;
  subtitleSentences = [];
  speakingSentence = -1;
  clearSubtitleHighlight();
  showBanner("");
  sysMsg("已重置（打断 + 清空 history + VAD 复位）；下一条消息将开启新会话。");
};
$("btnMic").onclick = toggleMic;
$("btnHangup").onclick = hangup;

// 刷新续聊：先恢复本地台账与 session_id，再把已确认轮次画回来
loadSessionState();
restoreChatUi();

// P1-6：告诉 voice.html 的兜底脚本「模块确实跑起来了」（否则 3s 后显示白屏提示）
(window as unknown as { __voiceBooted?: boolean }).__voiceBooted = true;

// token 预填：只从 sessionStorage 恢复（A1：不再从 URL 读 token，也不把 token 放进 URL）
(() => {
  const saved = storedToken();
  if (saved) $<HTMLInputElement>("tokenInput").value = saved;
  if (!window.isSecureContext) {
    showBanner("非安全上下文：getUserMedia 不可用，请改用 http://127.0.0.1:8320 或 localhost 打开。");
  }
})();
