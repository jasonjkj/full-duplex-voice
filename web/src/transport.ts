/**
 * 连接 IO 层（可注入依赖，Node 可测）：换票、socket 归属、token 存取。
 *
 * 为什么单独一层：voice.ts 里这些逻辑原先直接摸 `fetch` / `WebSocket` / `sessionStorage`，
 * Node 单测只能干瞪眼 —— 于是「401 无限重连」「旧 socket 拆掉新连接」这类事故
 * 一轮轮复现、一轮轮测不到。这里把外部依赖收成参数，判定写成纯函数/纯类。
 */

/** 换票结果：auth 是确定性失败（停重连），net 才是可退避的临时失败。 */
export type TicketResult =
  | { ok: true; ticket: string }
  | { ok: false; reason: "auth" }
  | { ok: false; reason: "net"; detail: string };

export interface FetchLikeResponse {
  ok: boolean;
  status: number;
  json(): Promise<unknown>;
}

export type FetchLike = (
  input: string,
  init?: { method?: string; headers?: Record<string, string>; cache?: "no-store" },
) => Promise<FetchLikeResponse>;

export const DEFAULT_TICKET_ENDPOINT = "/api/ws-ticket";

/**
 * POST 换票。分类规则（对应 P1-4）：
 *   401/403          → auth（token 错或没配，重试一万次也是 401）
 *   其他非 2xx        → net（服务端 5xx / 429 等，可退避）
 *   抛异常 / 坏 JSON   → net（网络断、被代理拦）
 *   200 但没 ticket   → net（服务端契约坏了，按临时故障处理）
 */
export async function requestTicket(
  fetchImpl: FetchLike,
  token: string,
  endpoint: string = DEFAULT_TICKET_ENDPOINT,
): Promise<TicketResult> {
  let res: FetchLikeResponse;
  try {
    res = await fetchImpl(endpoint, {
      method: "POST",
      headers: token ? { Authorization: `Bearer ${token}` } : {},
      cache: "no-store",
    });
  } catch (e) {
    return { ok: false, reason: "net", detail: (e as Error).message || String(e) };
  }
  if (res.status === 401 || res.status === 403 || !res.ok) {
    return res.status === 401 || res.status === 403
      ? { ok: false, reason: "auth" }
      : { ok: false, reason: "net", detail: `HTTP ${res.status}` };
  }
  let data: unknown;
  try {
    data = await res.json();
  } catch (e) {
    return { ok: false, reason: "net", detail: `响应不是 JSON：${(e as Error).message}` };
  }
  const ticket = (data as { ticket?: unknown } | null)?.ticket;
  if (typeof ticket !== "string" || !ticket) {
    return { ok: false, reason: "net", detail: "响应缺 ticket" };
  }
  return { ok: true, ticket };
}

/** 只有「当前连接」的 socket 回调才能改动全局状态（旧连接迟到的 onclose 必须无视）。 */
export class SocketOwner<T> {
  private current: T | null = null;

  adopt(sock: T): void {
    this.current = sock;
  }

  isCurrent(sock: T): boolean {
    return this.current === sock;
  }

  get value(): T | null {
    return this.current;
  }

  /**
   * 连接结束时认领：只有当前 socket 返回 true（并清空归属）。
   * 旧 socket 返回 false —— 调用方据此跳过 teardown，别把刚建好的新连接拆了。
   */
  release(sock: T): boolean {
    if (this.current !== sock) return false;
    this.current = null;
    return true;
  }
}

/** sessionStorage 的替身（Node 里没有；隐私模式下访问还会抛）。 */
export interface StorageLike {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

/** token 存取：存储不可用（隐私模式/配额满）时静默降级为「只在本次内存里用」。 */
export class TokenStore {
  constructor(
    private readonly key: string,
    private readonly storage: StorageLike | null,
  ) {}

  load(): string {
    if (!this.storage) return "";
    try {
      return this.storage.getItem(this.key) || "";
    } catch (_e) {
      return "";
    }
  }

  save(token: string): void {
    if (!this.storage) return;
    try {
      if (token) this.storage.setItem(this.key, token);
      else this.storage.removeItem(this.key);
    } catch (_e) {
      /* 忽略：token 丢了只影响下次预填 */
    }
  }
}
