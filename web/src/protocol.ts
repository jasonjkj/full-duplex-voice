/**
 * WS 协议 v1 的纯逻辑层（无 DOM / 无 WebSocket / 无浏览器 API）。
 *
 * 契约真源：docs/protocol/voice-ws-v1.yaml —— 本文件只放「能被 Node 直接单测」的
 * 事件收窄、hello 组装、帧解析、gen/turn_final 时序判定；DOM 与音频 IO 留在 voice.ts。
 * 这样 A2/A3/A5/A6/A7 的时序契约才有可执行断言（静态检查只能查名字与常量）。
 */

// ============ S→C JSON 事件 ============
export type ServerState = "listening" | "transcribing" | "thinking" | "speaking" | "idle";

export interface ReadyEvent {
  type: "session.ready";
  protocol: number;
  session_id?: string;
  asr?: { state?: string };
  llm?: { provider?: string; model?: string };
  tts?: { chain?: string[] };
  client?: { barge_in_rms?: number; frame_ms?: number; barge_mode?: string;
             turn_final?: boolean };
}
export interface WarmingEvent {
  type: "session.warming";
  component?: string;
}
export interface StateEvent {
  type: "session.state";
  v: ServerState;
  /** 只在服务端 reset 换代时带；不带 = 沿用本地键，不得清空。 */
  session_id?: string;
}

/**
 * 采纳服务端下发的会话键（`session.ready` / `session.state` 共用）。
 * 规则：非空白才覆盖；未下发 / 空串保持本地原值（老服务端兼容，不得清空）。
 */
export function adoptSessionId(current: string | null, incoming?: string | null): string | null {
  return incoming != null && incoming.trim() !== "" ? incoming : current;
}
export interface TranscriptEvent {
  type: "input.transcript";
  text?: string;
  final?: boolean;
}
export interface DeltaEvent {
  type: "response.text.delta";
  text?: string;
}
/** 逐句字幕：第 i 句（自 0 起）的原文，抵达时机与该句音频首帧同刻。 */
export interface SentenceEvent {
  type: "response.audio.sentence";
  gen?: number;
  i: number;
  text?: string;
}
export interface InterruptEvent {
  type: "response.interrupt";
  gen: number;
  seq: number;
  source?: "client" | "vad" | "reset";
}
export interface DoneEvent {
  type: "response.text.done";
  /** 原文（历史/上下文口径）；客户端台账按它落库，不要拿 display_text 回灌。 */
  text?: string;
  /** 仅用于屏幕排版（服务端已按句/段折行）；缺省时退回 text。 */
  display_text?: string;
  gen?: number;
  seq?: number;
}
export interface TurnFinalEvent {
  type: "response.audio.done";
  gen: number;
  seq: number;
}
export interface ErrorEvent {
  type: "error";
  code?: string;
  text?: string;
  fatal?: boolean;
}
export interface PongEvent {
  type: "pong";
  ts?: number;
}
/** 服务端撤回一条在途媒体（打断/换轮）：客户端必须把 `gen:seq` 的拼装桶丢掉。 */
export interface MediaAbortEvent {
  type: "response.media.abort";
  gen: number;
  seq: number;
  reason?: string;
}
/** 二期-4：先暂停后裁决 —— 暂停播放（缓冲保留），等 resume 或 interrupt。 */
export interface AudioPauseEvent {
  type: "response.audio.pause";
  gen: number;
  seq: number;
}
export interface AudioResumeEvent {
  type: "response.audio.resume";
  gen: number;
  seq: number;
}
export type ServerEvent =
  | ReadyEvent | WarmingEvent | StateEvent | TranscriptEvent | DeltaEvent
  | SentenceEvent
  | InterruptEvent | DoneEvent | TurnFinalEvent | ErrorEvent | PongEvent
  | MediaAbortEvent | AudioPauseEvent | AudioResumeEvent;

export const KNOWN_EVENT_TYPES = new Set([
  "session.ready", "session.warming", "session.state", "input.transcript",
  "response.text.delta", "response.audio.sentence", "response.interrupt",
  "response.text.done", "response.audio.done", "response.media.abort",
  "response.audio.pause", "response.audio.resume",
  "error", "pong",
]);

/** 收到 JSON 后运行时收窄：未知 type → console.warn 并丢弃，不炸。 */
export function narrowServerEvent(raw: unknown): ServerEvent | null {
  if (typeof raw !== "object" || raw === null) {
    console.warn("收到非对象 JSON 帧，已忽略", raw);
    return null;
  }
  const t = (raw as { type?: unknown }).type;
  if (typeof t !== "string" || !KNOWN_EVENT_TYPES.has(t)) {
    console.warn("未知事件类型，已忽略", raw);
    return null;
  }
  return raw as ServerEvent;
}

// ============ C→S 控制消息 ============
export interface HistoryEntry { role: "user" | "assistant"; content: string }

export interface HelloMsg {
  type: "session.hello";
  client: "web" | "android";
  protocol: 1;
  accept_audio?: string[];        // 能解的下行格式：pcm 优先，mp3 兜底
  session_id?: string;            // A4：会话恢复（可选；缺省 = 服务端新建）
  history?: HistoryEntry[];       // A4：历史上下文（可选；服务端按 history_turns 截尾）
}
export interface BargeInMsg { type: "input.barge_in" }
export interface PlaybackDoneMsg { type: "output.playback_done"; gen: number }
export interface ResetMsg { type: "session.reset" }
export interface PingMsg { type: "ping"; ts: number }
export type ClientMsg = HelloMsg | BargeInMsg | PlaybackDoneMsg | ResetMsg | PingMsg;
export type OutboundKind = ClientMsg["type"];

/** A3：握手封口 —— 除 hello 外，未收到 ready 前一律不发（ping/mic/playback_done 同理）。 */
export function outboundAllowed(kind: OutboundKind, helloDone: boolean): boolean {
  return kind === "session.hello" || helloDone;
}

function isHistoryEntry(m: unknown): m is HistoryEntry {
  if (typeof m !== "object" || m === null) return false;
  const o = m as { role?: unknown; content?: unknown };
  return (o.role === "user" || o.role === "assistant")
    && typeof o.content === "string" && o.content.trim().length > 0;
}

/** A4：只保留最近 limit 条合法历史（服务端还会按 llm.history_turns 再截一次）。 */
export function historyWindow(list: HistoryEntry[], limit = 20): HistoryEntry[] {
  return list.filter(isHistoryEntry).slice(-limit);
}

/** A4：组 hello。session_id / history 只有非空才带 —— 缺省行为与改造前完全一致。 */
export function buildHello(opts: { sessionId?: string | null; history?: HistoryEntry[] } = {}): HelloMsg {
  const hello: HelloMsg = {
    type: "session.hello", client: "web", protocol: 1, accept_audio: ["pcm", "mp3"],
  };
  const sid = (opts.sessionId || "").trim();
  if (sid) hello.session_id = sid;
  const hist = historyWindow(opts.history || []);
  if (hist.length) hello.history = hist;
  return hello;
}

// ============ A2：每次建链 gen 归零 ============
export interface ConnectionClock {
  gen: number;
  turnFinalGen: number | null;
  streamReceiving: boolean;
  /** 服务端是否声明 turn_final 定界能力（ready.client.turn_final）。 */
  turnFinalCapable: boolean;
}

/** 新连接必须从这里起步：gen=0、无定界帧、无在途分片（不复位会丢整段新会话音频）。 */
export function newConnectionClock(): ConnectionClock {
  return { gen: 0, turnFinalGen: null, streamReceiving: false, turnFinalCapable: false };
}

/** 新轮开始（transcript 定稿）：上一轮的定界帧作废，否则 playback_done 会拿旧世代放行。 */
export function startTurn(_state: { turnFinalGen: number | null; streamReceiving: boolean }):
    { turnFinalGen: number | null; streamReceiving: boolean } {
  return { turnFinalGen: null, streamReceiving: false };
}

// ============ A7：playback_done 权威门控 ============
export interface PlaybackGateState {
  playingCount: number;
  streamReceiving: boolean;
  turnFinalCapable: boolean;
  turnFinalGen: number | null;
  currentGen: number;
}

/**
 * 队列排空 + 非分片期 + 已收到本轮 turn_final，三者同时成立才可回报播放完毕。
 * 老服务端（无 turn_final 能力位）保持旧去抖行为（只看队列与分片态）。
 */
export function playbackDoneAllowed(s: PlaybackGateState): boolean {
  if (s.playingCount !== 0 || s.streamReceiving) return false;
  return s.turnFinalCapable ? s.turnFinalGen === s.currentGen : true;
}

// ============ A6：下行二进制帧 ============
export interface AudioHeader {
  type: "audio";
  gen: number;
  seq: number;
  sentence: number;
  mime: string;
  last?: boolean;
}
export interface MediaHeader {
  type: "image" | "video";
  gen: number;
  seq: number;
  mime: string;
  name?: string;
  part?: number;
  last?: boolean;
}
export interface DownlinkHeader {
  type: string;
  gen: number;
  seq: number;
  sentence: number;
  mime: string;
  last: boolean;
  part: number;
  name: string;
}

export interface DownlinkFrame {
  header: DownlinkHeader;
  payload: ArrayBuffer;
}

/** [0:4) u32 大端 header_len | [4:4+len) JSON 头 | payload；坏帧返回 null，不掀连接。 */
export function parseDownlinkFrame(buf: ArrayBuffer): DownlinkFrame | null {
  if (buf.byteLength < 4) return null;
  const dv = new DataView(buf);
  const headerLen = dv.getUint32(0, false);
  if (headerLen <= 0 || buf.byteLength < 4 + headerLen) return null;
  let raw: Record<string, unknown>;
  try {
    raw = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 4, headerLen)));
  } catch (_e) {
    return null;
  }
  if (typeof raw !== "object" || raw === null || typeof raw.type !== "string") return null;
  // 分片媒体必须带 gen/seq（拼装 key = gen:seq），缺一即坏帧
  if ((raw.type === "image" || raw.type === "video")
      && (typeof raw.gen !== "number" || typeof raw.seq !== "number")) return null;
  return {
    header: {
      type: raw.type,
      gen: typeof raw.gen === "number" ? raw.gen : 0,
      seq: typeof raw.seq === "number" ? raw.seq : 0,
      sentence: typeof raw.sentence === "number" ? raw.sentence : 0,
      mime: typeof raw.mime === "string" ? raw.mime : "",
      last: raw.last !== false,          // 缺省 = 本句最后一帧
      part: typeof raw.part === "number" ? raw.part : 0,
      name: typeof raw.name === "string" ? raw.name : "",
    },
    payload: buf.slice(4 + headerLen),
  };
}

// ============ 媒体分片拼装（含 media_abort 撤桶 + 超时回收） ============
export interface AssembledMedia {
  kind: "image" | "video";
  mime: string;
  name: string;
  bytes: Uint8Array;
}

interface MediaBucket {
  kind: "image" | "video";
  mime: string;
  name: string;
  chunks: Map<number, ArrayBuffer>;
  last: number | null;
  createdAt: number;
}

/** 分片媒体拼装桶：key = `gen:seq`。乱序到达、last 缺省、撤回、超时都在这里收口。 */
export class MediaAssembler {
  private buckets = new Map<string, MediaBucket>();

  constructor(private readonly ttlMs = 8000, private readonly now: () => number = Date.now) {}

  private static key(gen: number, seq: number): string {
    return `${gen}:${seq}`;
  }

  /** 收一片；凑齐返回成品，否则 null。 */
  push(header: MediaHeader, payload: ArrayBuffer): AssembledMedia | null {
    this.sweep();
    const key = MediaAssembler.key(header.gen, header.seq);
    let acc = this.buckets.get(key);
    if (!acc) {
      acc = {
        kind: header.type,
        mime: header.mime || (header.type === "video" ? "video/mp4" : "image/jpeg"),
        name: header.name || header.type,
        chunks: new Map(),
        last: null,
        createdAt: this.now(),
      };
      this.buckets.set(key, acc);
    }
    acc.chunks.set(header.part ?? 0, payload);
    // last 缺省 = 这一片就是全部（和音频帧一样）
    if (header.last !== false) acc.last = header.part ?? 0;
    if (acc.last === null) return null;
    for (let i = 0; i <= acc.last; i++) if (!acc.chunks.has(i)) return null;
    let size = 0;
    for (let i = 0; i <= acc.last; i++) size += (acc.chunks.get(i) as ArrayBuffer).byteLength;
    const bytes = new Uint8Array(size);
    let offset = 0;
    for (let i = 0; i <= acc.last; i++) {
      const chunk = new Uint8Array(acc.chunks.get(i) as ArrayBuffer);
      bytes.set(chunk, offset);
      offset += chunk.byteLength;
    }
    this.buckets.delete(key);
    return { kind: acc.kind, mime: acc.mime, name: acc.name, bytes };
  }

  /** media_abort：服务端撤回在途媒体 → 丢掉该桶（被打断的半截图不得再拼出来）。 */
  abort(gen: number, seq: number): boolean {
    return this.buckets.delete(MediaAssembler.key(gen, seq));
  }

  /** 超时回收：半截桶攒着不放（掉片/服务端漏发 last）会一直吃内存。 */
  sweep(): number {
    const now = this.now();
    let dropped = 0;
    for (const [key, b] of this.buckets) {
      if (now - b.createdAt >= this.ttlMs) {
        this.buckets.delete(key);
        dropped++;
      }
    }
    return dropped;
  }

  clear(): void {
    this.buckets.clear();
  }

  get size(): number {
    return this.buckets.size;
  }
}

// ============ P0：心跳死链判定（注入时钟，不碰 setInterval / DOM） ============
/** 每个 tick 的动作：send=继续发 ping；dead=迟迟没 pong，判死链、应主动断开。 */
export type PingTickAction = "send" | "dead";

/**
 * 一次 ping 发出后，满 deadAfterIntervals 个周期（默认 2 个 = 40s）都没等到 pong → dead。
 * 时钟由调用方注入（onTick(now)），Node 单测不必 sleep。
 * 口径修正（2026-11-05）：旧实现用 `>`，起点又是首个空 pending tick，实际是 3 个周期（60s），
 * 与注释/契约写的「2 个周期」不一致。这里改 `>=` 实现真 2 周期，并同步注释与测试。
 */
export class PingWatch {
  private pendingAt: number | null = null;

  constructor(
    private readonly intervalMs: number,
    private readonly deadAfterIntervals = 2,
  ) {}

  /** 定时器每 tick 调一次：先判死，再决定要不要继续发 ping。 */
  onTick(now: number): PingTickAction {
    if (this.pendingAt !== null && now - this.pendingAt >= this.intervalMs * this.deadAfterIntervals) {
      this.pendingAt = null;
      return "dead";
    }
    // 只在「没有待回 pong」时打点：未回则保留首次打点时间（每 tick 重置 = 判死永远触发不了）
    if (this.pendingAt === null) this.pendingAt = now;
    return "send";
  }

  /** 收到 pong：清零打点，下一次 tick 重新计时。 */
  onPong(): void {
    this.pendingAt = null;
  }

  /** 断链/停止心跳时复位，避免旧打点带到新连接。 */
  reset(): void {
    this.pendingAt = null;
  }

  /** 仅给断言用：当前待回 pong 的首次打点时间。 */
  get pendingSince(): number | null {
    return this.pendingAt;
  }
}

// ============ P0：自动重连链（失败后「是否仍有下一次重试」的状态转移） ============
/** 一次连接尝试的失败类别：auth=确定性失败（401/403）；net=临时；closed=连接被关。 */
export type ConnectFailure = "auth" | "net" | "closed";

/** 退避计时器的最小接口：生产传 setTimeout/clearTimeout，单测传假实现。 */
export interface ReconnectTimers {
  set(fn: () => void, ms: number): unknown;
  clear(handle: unknown): void;
}

export interface ReconnectPlan {
  /** 是否已排下一次退避（false = 重连链熄灭）。 */
  scheduled: boolean;
  attempt: number;
  delayMs: number;
}

/**
 * 重连链状态机：次数、退避定时器、以及「失败后是否继续」的判定都在这里。
 * 供 voice.ts 只做 UI 副作用，单测用假计时器直接断言「还有一个待触发定时器」。
 */
export class ReconnectChain {
  private attempt = 0;
  private timer: unknown = null;

  constructor(
    private readonly timers: ReconnectTimers,
    private readonly retry: () => void,
    private readonly delayFor: (attempt: number) => number,
    /** 连续失败上限：到顶就熄灭自动链，等用户手动重连（收到 ready 才归零）。 */
    private readonly maxAttempts: number = 10,
  ) {}

  /** 一次尝试失败后：net/closed 续链排下一次；auth 是确定性失败，终止。 */
  onFailure(kind: ConnectFailure): ReconnectPlan {
    // net 是临时故障（服务端重启的 502 也算）：自动链必须继续退避，否则重连链一次性熄灭
    if (kind === "auth") {
      this.cancel();
      return { scheduled: false, attempt: this.attempt, delayMs: 0 };
    }
    // 2026-11-08 主人拍板：10 次到顶就停，不再无限空转（约 3 分钟），交给用户手动重连
    if (this.attempt >= this.maxAttempts) {
      this.cancel();
      return { scheduled: false, attempt: this.attempt, delayMs: 0 };
    }
    this.cancel();
    const attempt = this.attempt + 1;
    const delayMs = this.delayFor(attempt);
    this.attempt = attempt;
    this.timer = this.timers.set(() => {
      this.timer = null;
      this.retry();
    }, delayMs);
    return { scheduled: true, attempt, delayMs };
  }

  /** 连上/用户手动重连：退避计数归零并撤掉在途定时器。 */
  onConnected(): void {
    this.attempt = 0;
    this.cancel();
  }

  cancel(): void {
    if (this.timer !== null) {
      this.timers.clear(this.timer);
      this.timer = null;
    }
  }

  get pending(): boolean {
    return this.timer !== null;
  }

  /** 自动链已到次数上限（不是 auth 终止）：调用方要提示用户手动重连。 */
  get exhausted(): boolean {
    return this.attempt >= this.maxAttempts;
  }

  get attempts(): number {
    return this.attempt;
  }
}
