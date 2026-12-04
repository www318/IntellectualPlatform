/**
 * The one HTTP + SSE client both front ends use.
 *
 * Responsibilities kept here, and nowhere else:
 *   * bearer injection (except for login/refresh);
 *   * a single concurrent 401 retry — six parallel panel loads must trigger one
 *     refresh, not six;
 *   * turning a non-2xx body into an ``ApiError`` with the server's detail;
 *   * reading a ``text/event-stream`` with a real parser instead of splitting on
 *     newlines at the transport layer.
 *
 * Deliberately not here: endpoint catalogue, DTO types, storage of tokens.
 */
import type { SessionStore } from "./session";

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly requestId?: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

/** 普通请求的默认超时；SSE 不套用该值，由调用方用 signal/服务端 timeout 控制。 */
export const DEFAULT_REQUEST_TIMEOUT_MS = 30_000;

export interface RequestOptions {
  method?: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  /** JSON body; ignored when ``form`` is set. */
  body?: unknown;
  /** multipart body. The browser must add its own boundary. */
  form?: FormData;
  headers?: Record<string, string>;
  signal?: AbortSignal;
  /** Login and refresh must not carry a stale bearer. */
  anonymous?: boolean;
  /** Return the parsed body (default) or the raw ``Response``. */
  raw?: boolean;
  /** 覆盖默认 30s；仅作用于普通请求，不影响 SSE 流的生命周期。 */
  timeoutMs?: number;
  /** 调用方已有追踪 id 时透传；默认自动生成。 */
  requestId?: string;
}

export interface StreamEvent {
  id: string | null;
  event: string | null;
  data: string;
}

export interface ApiClientOptions {
  /** Origin including the API prefix, e.g. ``http://localhost:18000/api``. */
  baseUrl: string;
  session: SessionStore;
  fetchImpl?: typeof fetch;
  /** Called once when a retry still returns 401: the shell returns to login. */
  onUnauthorized?: () => void;
}

export interface ApiClient {
  readonly origin: string;
  request<T>(path: string, options?: RequestOptions): Promise<T>;
  /** Yields one item per SSE frame; caller decides when to break. */
  stream(path: string, options?: RequestOptions): AsyncGenerator<StreamEvent, void, void>;
  setUnauthorizedHandler(handler: (() => void) | null): void;
}

const ANONYMOUS_PATHS = new Set(["/auth/login", "/auth/refresh"]);

export function createApiClient(options: ApiClientOptions): ApiClient {
  const base = options.baseUrl.replace(/\/+$/, "");
  const fetchImpl = options.fetchImpl ?? globalThis.fetch.bind(globalThis);
  let renewal: Promise<boolean> | null = null;
  let unauthorizedHandler = options.onUnauthorized ?? null;

  function newRequestId(): string {
    const uuid = globalThis.crypto?.randomUUID?.();
    return uuid ?? `ipx-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
  }

  /**
   * 合并调用方 signal 与单次请求超时。
   * 超时与主动取消都通过同一个 AbortController 传给 fetch，避免两套取消路径。
   */
  function guardSignal(external: AbortSignal | undefined, timeoutMs: number) {
    const controller = new AbortController();
    let timedOut = false;
    const timer = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, timeoutMs);
    const onAbort = () => controller.abort();
    if (external) {
      if (external.aborted) controller.abort();
      else external.addEventListener("abort", onAbort, { once: true });
    }
    return {
      signal: controller.signal,
      timedOut: () => timedOut,
      dispose() {
        clearTimeout(timer);
        external?.removeEventListener("abort", onAbort);
      },
    };
  }

  function isAnonymous(path: string, explicit?: boolean): boolean {
    return explicit ?? ANONYMOUS_PATHS.has(path);
  }

  function buildBody(payload: RequestOptions): { body: BodyInit | undefined; headers: Headers } {
    const headers = new Headers(payload.headers);
    if (payload.form) return { body: payload.form, headers };
    if (payload.body === undefined) return { body: undefined, headers };
    headers.set("Content-Type", "application/json");
    return { body: JSON.stringify(payload.body), headers };
  }

  function send(path: string, payload: RequestOptions, requestId: string): Promise<Response> {
    const { body, headers } = buildBody(payload);
    const anonymous = isAnonymous(path, payload.anonymous);
    const token = anonymous ? null : options.session.token();
    if (token) headers.set("Authorization", `Bearer ${token}`);
    if (!headers.has("X-Request-Id")) headers.set("X-Request-Id", requestId);
    return fetchImpl(`${base}${path}`, {
      method: payload.method ?? (body ? "POST" : "GET"),
      headers,
      body,
      signal: payload.signal,
    });
  }

  /** One refresh at a time; a failed refresh logs the shell out exactly once. */
  async function renew(): Promise<boolean> {
    const refreshToken = options.session.refreshToken();
    if (!refreshToken) return false;
    renewal ??= (async () => {
      try {
        const guard = guardSignal(undefined, DEFAULT_REQUEST_TIMEOUT_MS);
        let response: Response;
        try {
          response = await fetchImpl(`${base}/auth/refresh`, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ refresh_token: refreshToken }),
            signal: guard.signal,
          });
        } finally {
          guard.dispose();
        }
        if (!response.ok) return false;
        const result = (await response.json()) as { access_token?: string; refresh_token?: string };
        if (!result.access_token) return false;
        await options.session.set(result.access_token, result.refresh_token);
        return true;
      } catch {
        return false;
      } finally {
        renewal = null;
      }
    })();
    return renewal;
  }

  async function fail(response: Response, requestId: string): Promise<never> {
    const payload = (await response.json().catch(() => ({}))) as { detail?: unknown };
    const detail = payload.detail;
    const message =
      typeof detail === "string"
        ? detail
        : detail !== undefined
          ? JSON.stringify(detail)
          : `请求失败 (${response.status})`;
    throw new ApiError(message, response.status, requestId);
  }

  async function request<T>(path: string, payload: RequestOptions = {}): Promise<T> {
    const requestId = payload.requestId ?? newRequestId();
    const timeoutMs = payload.timeoutMs ?? DEFAULT_REQUEST_TIMEOUT_MS;
    const timeoutLabel =
      timeoutMs >= 1000 ? `${Math.round(timeoutMs / 1000)} 秒` : `${timeoutMs} 毫秒`;

    const attempt = async (): Promise<Response> => {
      const guard = guardSignal(payload.signal, timeoutMs);
      try {
        return await send(path, { ...payload, signal: guard.signal }, requestId);
      } catch (error) {
        if (guard.timedOut()) {
          throw new ApiError(`请求超时（${timeoutLabel}）`, 0, requestId);
        }
        throw error;
      } finally {
        guard.dispose();
      }
    };

    let response: Response;
    try {
      response = await attempt();
      if (response.status === 401 && !isAnonymous(path, payload.anonymous)) {
        if (await renew()) response = await attempt();
        if (response.status === 401) unauthorizedHandler?.();
      }
    } catch (error) {
      if (error instanceof ApiError) throw error;
      // 调用方主动取消不是连接故障：原样抛出 AbortError，让上层按“已取消”处理。
      if (payload.signal?.aborted) throw error;
      throw new ApiError(`无法连接服务 ${base}`, 0, requestId);
    }
    if (!response.ok) await fail(response, requestId);
    if (payload.raw) return response as unknown as T;
    if (response.status === 204) return null as T;
    return (await response.json()) as T;
  }

  async function* stream(path: string, payload: RequestOptions = {}): AsyncGenerator<StreamEvent, void, void> {
    const requestId = payload.requestId ?? newRequestId();
    // 流不套用默认超时：SSE 生命周期由调用方 signal 和服务端 timeout 控制。
    const open = () =>
      send(
        path,
        {
          ...payload,
          method: payload.method ?? "GET",
          headers: { ...payload.headers, Accept: "text/event-stream" },
        },
        requestId,
      );
    let response = await open();
    // 访问令牌 15 分钟过期：SSE 与普通请求必须共享同一条刷新路径，
    // 否则面板里发的第一条流式请求会在过期瞬间直接 401。
    if (response.status === 401 && !isAnonymous(path, payload.anonymous)) {
      if (await renew()) response = await open();
      if (response.status === 401) unauthorizedHandler?.();
    }
    if (!response.ok) await fail(response, requestId);
    if (!response.body) return;

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    try {
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        // Frames end with a blank line; CRLF is normalised by the servers we run.
        let boundary = buffer.search(/\r?\n\r?\n/);
        while (boundary !== -1) {
          const frame = buffer.slice(0, boundary);
          buffer = buffer.slice(boundary + (buffer[boundary] === "\r" ? 4 : 2));
          const parsed = parseFrame(frame);
          if (parsed) yield parsed;
          boundary = buffer.search(/\r?\n\r?\n/);
        }
      }
      const tail = parseFrame(buffer);
      if (tail) yield tail;
    } finally {
      reader.cancel().catch(() => undefined);
    }
  }

  return {
    origin: base,
    request,
    stream,
    setUnauthorizedHandler(handler) {
      unauthorizedHandler = handler;
    },
  };
}

/** Minimal SSE frame parser: comments and unknown fields are ignored. */
export function parseFrame(frame: string): StreamEvent | null {
  if (!frame.trim()) return null;
  let id: string | null = null;
  let event: string | null = null;
  const data: string[] = [];
  for (const rawLine of frame.split(/\r?\n/)) {
    if (!rawLine || rawLine.startsWith(":")) continue;
    const separator = rawLine.indexOf(":");
    const field = separator === -1 ? rawLine : rawLine.slice(0, separator);
    const value = separator === -1 ? "" : rawLine.slice(separator + 1).replace(/^ /, "");
    if (field === "id") id = value;
    else if (field === "event") event = value;
    else if (field === "data") data.push(value);
  }
  if (!data.length) return null;
  return { id, event, data: data.join("\n") };
}
