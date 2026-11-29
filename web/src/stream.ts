/**
 * Web 客户端的纯 UI 策略（无 DOM）：流式节流、滚动贴底判定、重连退避。
 * 抽出来是为了让 B1/B2/B3/B4 的时序/边界能被 Node 单测钉住（voice.ts 只做 DOM 副作用）。
 */

/** B1：40ms 合帧。push 只累加；定时器触发或 flush() 才把整段交给 emit。 */
export class StreamThrottle {
  private pending = "";
  private timer: ReturnType<typeof setTimeout> | null = null;

  constructor(
    private readonly emit: (text: string) => void,
    private readonly intervalMs = 40,
  ) {}

  push(text: string): void {
    if (!text) return;
    this.pending += text;
    if (this.timer === null) {
      this.timer = setTimeout(() => {
        this.timer = null;
        this.emitPending();
      }, this.intervalMs);
    }
  }

  /** 收尾/打断/挂断/切会话必须调用：最后一帧不能丢。 */
  flush(): void {
    if (this.timer !== null) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    this.emitPending();
  }

  /** 清空未发送内容（如切换会话后旧帧不得吐到新气泡）。 */
  clear(): void {
    if (this.timer !== null) {
      clearTimeout(this.timer);
      this.timer = null;
    }
    this.pending = "";
  }

  get pendingLength(): number {
    return this.pending.length;
  }

  private emitPending(): void {
    if (!this.pending) return;
    const out = this.pending;
    this.pending = "";
    this.emit(out);
  }
}

/**
 * B1b：逐字追赶显示。
 *
 * 服务端推得快（实测 130 字在 0.6s 内到齐、每片 10~15 字），直接落 DOM 就是
 * 「一块块往外蹦」。这里把收到的文本先攒着，再按稳定速率逐字吐出：
 * 平时 [baseCps]，积压超过 [burstThreshold] 字时切 [burstCps] 追赶，
 * 保证既像打字，又不会长期落后于实际内容。
 */
export class TypingReveal {
  private buf = "";
  private acc = 0;

  constructor(
    private readonly baseCps = 18,
    private readonly burstCps = 60,
    private readonly burstThreshold = 60,
  ) {}

  push(text: string): void {
    this.buf += text;
  }

  /** 按经过时间吐出该显示的片段（纯计算，不做 DOM）。 */
  take(elapsedMs: number): string {
    if (!this.buf || elapsedMs <= 0) return "";
    const rate = this.buf.length > this.burstThreshold ? this.burstCps : this.baseCps;
    this.acc += rate * elapsedMs / 1000;
    const n = Math.min(Math.floor(this.acc), this.buf.length);
    if (n <= 0) return "";
    this.acc -= n;
    const out = this.buf.slice(0, n);
    this.buf = this.buf.slice(n);
    return out;
  }

  /** 收尾：剩余一次性吐完（done/打断/挂断都走这里，最后一帧不能留）。 */
  flush(): string {
    const out = this.buf;
    this.buf = "";
    this.acc = 0;
    return out;
  }

  /** 切会话/断线：未显示的内容一律丢弃。 */
  clear(): void {
    this.buf = "";
    this.acc = 0;
  }

  get pendingLength(): number {
    return this.buf.length;
  }
}

/** B2：离底部 slop 像素内才自动滚；用户上翻后不再被长回答拽回。 */
export function isNearBottom(
  m: { scrollHeight: number; scrollTop: number; clientHeight: number },
  slop = 48,
): boolean {
  return m.scrollHeight - m.scrollTop - m.clientHeight < slop;
}

/** B3/B4：指数退避 1s→2s→4s→8s→16s→30s（封顶）；连续 10 次失败由 ReconnectChain 停链。 */
export function reconnectDelayMs(attempt: number, baseMs = 1000, maxMs = 30000): number {
  const n = Math.max(1, Math.floor(attempt));
  return Math.min(maxMs, baseMs * 2 ** (n - 1));
}
