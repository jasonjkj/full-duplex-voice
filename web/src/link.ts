// 连接生命周期守护：**纯逻辑**，不碰 DOM / WebSocket / AudioContext，Node 单测可直接钉住。
//
// 2026-11-05 审计的两条理由：
//   C（P1）`ready` 之前的半开连接无人守护：socket 变 OPEN 后服务端从不发 ready（代理吞 hello /
//          后端卡住），而 startPing() 只在 onReady 里起 → 既没心跳也没 onclose，死链永远判不出来；
//          下一轮重连定时器又会被 `CONNECTING|OPEN` 的提前 return 挡回，重连链无声熄灭。
//   D      这些决策原先全埋在 voice.ts 的 DOM 回调里，web/test 一行都测不到。
// 所以：裁决与计时全部搬到这里，voice.ts 只负责把 socket 状态喂进来 + 执行副作用。

/** 计时器最小接口：生产传 setTimeout/clearTimeout，单测传假实现。 */
export interface GuardTimers {
  set(fn: () => void, ms: number): unknown;
  clear(handle: unknown): void;
}

/** 握手（ready）等待上限：代理吞 hello / 后端卡住时，靠它把半开连接判掉。 */
export const READY_TIMEOUT_MS = 5000;

/** 当前连接对「要不要新建一个 socket」的观感（由 voice.ts 用真 socket 状态换算）。 */
export type LinkState = "none" | "connecting" | "open-pending-ready" | "connected";

export type ConnectDecision = "proceed" | "ignore" | "schedule";

/**
 * connect() 入口裁决。
 * - proceed ：可以新建 socket
 * - ignore  ：已经接通，什么都不用做
 * - schedule：已有连接挂着但没产出（CONNECTING 长挂 / OPEN 但没 ready）——自动链必须排下一次。
 *             旧实现在这里直接 `return`，把这次重试吞掉，定时器不再存在，重连链就此熄灭。
 */
export function decideConnect(state: LinkState): ConnectDecision {
  if (state === "none") return "proceed";
  if (state === "connected") return "ignore";
  return "schedule";
}

/**
 * `ready` 前的手握超时守护：socket 变 OPEN 就 arm，收到 ready 就 clear。
 * 超时回调里由调用方主动 close；随后 onclose → 续链，状态条不会停在「已断线 · 第 N 次」。
 */
export class ReadyWatch {
  private timer: unknown = null;

  constructor(
    private readonly timers: GuardTimers,
    private readonly timeoutMs: number,
    private readonly onTimeout: () => void,
  ) {}

  arm(): void {
    this.clear();                     // 重连风暴时只留最后一个，不叠加
    this.timer = this.timers.set(() => {
      this.timer = null;              // 先撤标记再回调：回调里即便抛错也不会被当成本地挂起
      this.onTimeout();
    }, this.timeoutMs);
  }

  clear(): void {
    if (this.timer !== null) {
      this.timers.clear(this.timer);
      this.timer = null;
    }
  }

  get armed(): boolean {
    return this.timer !== null;
  }
}
