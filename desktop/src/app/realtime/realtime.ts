/**
 * 可续传实时事件循环。
 *
 * 所有运行/会话事件流共享同一套连接语义，但各自的业务事件表与快照接口不同：
 *
 * - 从游标建连，重连时用最近游标续传；
 * - 按业务键去重，重连回放的重复帧不会重复展示；
 * - 终态事件或 recover 返回 terminal 时结束，不再重连；
 * - 断线后先走一次快照补齐（recover），再按固定间隔重连；
 * - 4xx 这类确定性失败不重连：重试只会按固定间隔制造同样的失败请求与
 *   控制台报错（例如 404 的会话不存在、403 无权限）；
 * - 调用方 abort 即停止，不产生悬挂连接。
 *
 * 这里不定义任何业务事件名，也不改变服务端契约；解析与去重键由调用方提供。
 */

export type RealtimeConnection =
  | "idle"
  | "connecting"
  | "live"
  | "reconnecting"
  | "polling"
  | "closed"
  | "failed";

export type RealtimeKey = string | number;

export interface RealtimeFrame<T> {
  item: T;
  /** 本帧推进后的续传游标；不填则保持当前游标。 */
  cursor?: number;
  /** 服务端明确表示流已终结。 */
  terminal?: boolean;
  /** 服务端收尾帧（例如 timeout）：不展示、不推进游标，补齐快照后按需重连。 */
  timeout?: boolean;
}

export interface RealtimePage<T> {
  items: T[];
  cursor: number;
  terminal?: boolean;
}

export interface RealtimeSource<T, Raw = T> {
  /** 源标识；变化时调用方会重置已收到的事件。 */
  key: string;
  open(after: number, signal: AbortSignal): AsyncGenerator<Raw, void, void>;
  interpret(raw: Raw, cursor: number): RealtimeFrame<T> | null;
  keyOf(item: T): RealtimeKey;
  /** 断流后的快照补齐；返回 terminal 时结束。 */
  recover?(after: number, signal: AbortSignal): Promise<RealtimePage<T>>;
  /** 默认 true；false 时流结束即停止（一次性事件流）。 */
  reconnect?: boolean;
  /**
   * 判定某个错误是否值得重连；默认只重连可能自愈的失败（网络层、5xx）。
   * 4xx 是确定性失败，重连只会反复产生同样的失败请求。
   */
  shouldRetry?(error: unknown): boolean;
  /** 流正常结束且没有任何事件时停止，避免空转。 */
  stopWhenEmpty?: boolean;
  retryDelayMs?: number;
  onSettled?(): void;
}

export interface RealtimeHandlers<T> {
  onItem(item: T): void;
  onConnection(state: RealtimeConnection): void;
  onError(message: string): void;
  onCursor(cursor: number): void;
  onTerminal(): void;
  onSettled(): void;
}

/** 手动续传的起点：从已有游标继续，并记住已经展示过的业务键。 */
export interface RealtimeResume {
  cursor?: number;
  seen?: Iterable<RealtimeKey>;
}

const DEFAULT_RETRY_DELAY_MS = 3000;

/**
 * 默认重试判定：只有可能自愈的失败才重连。
 *
 * 错误带 HTTP 状态码时，4xx 是确定性失败（404 会话不存在、403 无权限、
 * 401 未认证），按固定间隔重连只会反复制造同样的失败请求与浏览器控制台
 * 报错；408（请求超时）与 429（限流）例外。无状态码（网络中断、流被截断）
 * 与 5xx 值得重连。
 */
export function isRetryableRealtimeError(cause: unknown): boolean {
  const status = (cause as { status?: unknown } | null)?.status;
  if (typeof status !== "number") return true;
  if (status === 408 || status === 429) return true;
  return status < 400 || status >= 500;
}

function sleep(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve) => {
    if (signal.aborted) {
      resolve();
      return;
    }
    const done = () => {
      clearTimeout(timer);
      signal.removeEventListener("abort", done);
      resolve();
    };
    const timer = setTimeout(done, ms);
    signal.addEventListener("abort", done, { once: true });
  });
}

export async function runRealtimeLoop<T, Raw>(
  source: RealtimeSource<T, Raw>,
  handlers: RealtimeHandlers<T>,
  signal: AbortSignal,
  resume?: RealtimeResume,
): Promise<void> {
  const reconnect = source.reconnect !== false;
  const retryDelayMs = source.retryDelayMs ?? DEFAULT_RETRY_DELAY_MS;
  const seen = new Set<RealtimeKey>(resume?.seen ?? []);
  let cursor = resume?.cursor ?? 0;
  let alive = true;

  const stop = () => {
    alive = false;
  };
  signal.addEventListener("abort", stop, { once: true });

  const accept = (item: T) => {
    const key = source.keyOf(item);
    if (seen.has(key)) return;
    seen.add(key);
    handlers.onItem(item);
  };

  const advance = (next: number | undefined) => {
    if (typeof next !== "number" || next <= cursor) return;
    cursor = next;
    handlers.onCursor(cursor);
  };

  const close = () => {
    handlers.onConnection("closed");
    handlers.onSettled();
  };

  const settle = () => {
    handlers.onTerminal();
    close();
  };

  handlers.onConnection("connecting");

  while (alive) {
    let received = false;
    let failed = false;

    try {
      for await (const raw of source.open(cursor, signal)) {
        if (!alive) return;
        const frame = source.interpret(raw, cursor);
        if (!frame) continue;
        if (frame.timeout) {
          handlers.onSettled();
          break;
        }
        advance(frame.cursor);
        handlers.onConnection("live");
        handlers.onError("");
        accept(frame.item);
        received = true;
        if (frame.terminal) {
          settle();
          return;
        }
      }
    } catch (cause) {
      if (!alive || signal.aborted) return;
      failed = true;
      handlers.onError(cause instanceof Error ? cause.message : String(cause));
      if (!reconnect) {
        // 一次性事件流断开即视为结束；调用方据此停止“实时刷新”提示。
        settle();
        return;
      }
      const shouldRetry = source.shouldRetry ?? isRetryableRealtimeError;
      if (!shouldRetry(cause)) {
        // 确定性失败：停止重连，保留错误与已收到的事件；手动重连仍然可用。
        handlers.onConnection("failed");
        return;
      }
      handlers.onConnection("reconnecting");
    }

    if (!alive) return;

    if (source.recover) {
      if (!failed) handlers.onConnection("polling");
      try {
        const page = await source.recover(cursor, signal);
        if (!alive) return;
        for (const item of page.items) accept(item);
        advance(page.cursor);
        // 补齐成功说明中断已恢复；不把刚才的临时网络错误留在页面上。
        handlers.onError("");
        if (page.terminal) {
          settle();
          return;
        }
      } catch {
        // 补齐失败保留游标，下一轮重连继续尝试。
      }
    }

    if (!reconnect) {
      close();
      return;
    }
    if (source.stopWhenEmpty && !received && !failed && cursor === 0) {
      close();
      return;
    }

    handlers.onSettled();
    handlers.onConnection("reconnecting");
    await sleep(retryDelayMs, signal);
  }
}
