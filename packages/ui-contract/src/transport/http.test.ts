import { describe, expect, it, vi } from "vitest";

import { createApiClient, parseFrame } from "./http";
import { SessionStore, type TokenPair } from "./session";

function memoryStorage(initial: TokenPair = { access: null, refresh: null }) {
  let pair = { ...initial };
  return {
    async load() {
      return { ...pair };
    },
    async save(next: TokenPair) {
      pair = { ...next };
    },
    async clear() {
      pair = { access: null, refresh: null };
    },
    peek: () => pair,
  };
}

function sseResponse(body: string, status = 200): Response {
  const encoder = new TextEncoder();
  return new Response(
    new ReadableStream({
      start(controller) {
        controller.enqueue(encoder.encode(body));
        controller.close();
      },
    }),
    { status, headers: { "Content-Type": "text/event-stream" } },
  );
}

describe("parseFrame", () => {
  it("joins multi-line data and keeps id and event", () => {
    const frame = "id: 7\nevent: step_finished\ndata: {\"a\":1}\ndata: {\"b\":2}";
    expect(parseFrame(frame)).toEqual({
      id: "7",
      event: "step_finished",
      data: '{"a":1}\n{"b":2}',
    });
  });

  it("ignores heartbeat comments and empty frames", () => {
    expect(parseFrame(": keep-alive")).toBeNull();
    expect(parseFrame("   ")).toBeNull();
  });
});

describe("createApiClient", () => {
  it("injects the bearer token except on login", async () => {
    const storage = memoryStorage({ access: "access-1", refresh: "refresh-1" });
    const session = new SessionStore(storage);
    await session.hydrate();
    const calls: Array<{ url: string; auth: string | null }> = [];
    const fetchImpl = vi.fn(async (url: string, init?: RequestInit) => {
      const headers = new Headers(init?.headers);
      calls.push({ url, auth: headers.get("Authorization") });
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    });

    const client = createApiClient({
      baseUrl: "http://localhost:18000/api",
      session,
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    await client.request("/runs");
    await client.request("/auth/login", { method: "POST", body: { email: "a@b.c" } });

    expect(calls[0]).toEqual({ url: "http://localhost:18000/api/runs", auth: "Bearer access-1" });
    expect(calls[1].auth).toBeNull();
  });

  it("refreshes once for concurrent 401s", async () => {
    const storage = memoryStorage({ access: "stale", refresh: "refresh-1" });
    const session = new SessionStore(storage);
    await session.hydrate();

    let refreshCalls = 0;
    const fetchImpl = vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith("/auth/refresh")) {
        refreshCalls += 1;
        return new Response(JSON.stringify({ access_token: "fresh" }), { status: 200 });
      }
      const auth = new Headers(init?.headers).get("Authorization");
      return new Response("{}", { status: auth === "Bearer stale" ? 401 : 200 });
    }) as unknown as typeof fetch;

    const client = createApiClient({ baseUrl: "http://api/api", session, fetchImpl });

    // Four parallel requests share one renewal.
    await Promise.all([
      client.request("/a"),
      client.request("/b"),
      client.request("/c"),
      client.request("/d"),
    ]);

    expect(refreshCalls).toBe(1);
    expect(session.token()).toBe("fresh");
  });

  it("turns a non-2xx detail into ApiError", async () => {
    const session = new SessionStore(memoryStorage({ access: "t", refresh: null }));
    const fetchImpl = async () =>
      new Response(JSON.stringify({ detail: "文档不存在" }), { status: 404 });
    const client = createApiClient({
      baseUrl: "http://api/api",
      session,
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });
    await expect(client.request("/documents/x")).rejects.toMatchObject({
      message: "文档不存在",
      status: 404,
    });
  });

  it("aborts a slow request with a timeout ApiError", async () => {
    vi.useFakeTimers();
    try {
      const session = new SessionStore(memoryStorage({ access: "t", refresh: null }));
      const fetchImpl = vi.fn(
        (_url: string, init?: RequestInit) =>
          new Promise<Response>((_resolve, reject) => {
            init?.signal?.addEventListener("abort", () => reject(new Error("aborted")));
          }),
      ) as unknown as typeof fetch;
      const client = createApiClient({ baseUrl: "http://api/api", session, fetchImpl });

      const pending = client.request("/slow", { timeoutMs: 20 });
      const assertion = expect(pending).rejects.toMatchObject({
        status: 0,
        message: "请求超时（20 毫秒）",
      });
      await vi.advanceTimersByTimeAsync(25);
      await assertion;
    } finally {
      vi.useRealTimers();
    }
  });

  it("attaches one request id across a 401 retry", async () => {
    const storage = memoryStorage({ access: "stale", refresh: "refresh-1" });
    const session = new SessionStore(storage);
    await session.hydrate();

    const ids: string[] = [];
    const fetchImpl = vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith("/auth/refresh")) {
        return new Response(JSON.stringify({ access_token: "fresh" }), { status: 200 });
      }
      ids.push(new Headers(init?.headers).get("X-Request-Id") ?? "");
      const auth = new Headers(init?.headers).get("Authorization");
      return new Response("{}", { status: auth === "Bearer stale" ? 401 : 200 });
    }) as unknown as typeof fetch;

    const client = createApiClient({ baseUrl: "http://api/api", session, fetchImpl });
    await client.request("/runs");

    expect(ids).toHaveLength(2);
    expect(ids[0]).toBeTruthy();
    expect(ids[0]).toBe(ids[1]);
  });

  it("keeps a caller supplied request id", async () => {
    const session = new SessionStore(memoryStorage({ access: "t", refresh: null }));
    let seen: string | null = null;
    const fetchImpl = async (_url: string, init?: RequestInit) => {
      seen = new Headers(init?.headers).get("X-Request-Id");
      return new Response("{}", { status: 200 });
    };
    const client = createApiClient({
      baseUrl: "http://api/api",
      session,
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });
    await client.request("/runs", { requestId: "req-fixed" });
    expect(seen).toBe("req-fixed");
  });

  it("refreshes the token on a 401 from a stream and retries once", async () => {
    const storage = memoryStorage({ access: "stale", refresh: "refresh-1" });
    const session = new SessionStore(storage);
    await session.hydrate();

    let refreshCalls = 0;
    const fetchImpl = vi.fn(async (url: string, init?: RequestInit) => {
      if (url.endsWith("/auth/refresh")) {
        refreshCalls += 1;
        return new Response(JSON.stringify({ access_token: "fresh" }), { status: 200 });
      }
      const auth = new Headers(init?.headers).get("Authorization");
      if (auth !== "Bearer fresh") {
        return new Response(JSON.stringify({ detail: "Invalid or expired access token" }), { status: 401 });
      }
      return sseResponse('data: {"n":1}\n\n');
    }) as unknown as typeof fetch;

    const client = createApiClient({ baseUrl: "http://api/api", session, fetchImpl });

    const seen: string[] = [];
    for await (const event of client.stream("/agent/chat/stream", { method: "POST" })) {
      seen.push(event.data);
    }

    expect(refreshCalls).toBe(1);
    expect(seen).toEqual(['{"n":1}']);
  });

  it("returns to login when a stream 401 cannot be refreshed", async () => {
    const storage = memoryStorage({ access: "stale", refresh: "refresh-1" });
    const session = new SessionStore(storage);
    await session.hydrate();

    const fetchImpl = vi.fn(async (url: string) => {
      if (url.endsWith("/auth/refresh")) {
        return new Response(JSON.stringify({ detail: "refresh revoked" }), { status: 401 });
      }
      return new Response(JSON.stringify({ detail: "Invalid or expired access token" }), { status: 401 });
    }) as unknown as typeof fetch;

    const client = createApiClient({ baseUrl: "http://api/api", session, fetchImpl });
    const onUnauthorized = vi.fn();
    client.setUnauthorizedHandler(onUnauthorized);

    await expect(
      (async () => {
        for await (const _event of client.stream("/agent/chat/stream", { method: "POST" })) {
          // no frames expected
        }
      })(),
    ).rejects.toMatchObject({ status: 401, message: "Invalid or expired access token" });
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
  });

  it("reads SSE frames across chunk boundaries", async () => {
    const session = new SessionStore(memoryStorage({ access: "t", refresh: null }));
    const fetchImpl = async () => sseResponse("id: 1\nevent: plan\ndata: {\"n\":1}\n\nid: 2\ndata: {\"n\":2}\n\n");
    const client = createApiClient({
      baseUrl: "http://api/api",
      session,
      fetchImpl: fetchImpl as unknown as typeof fetch,
    });

    const seen: string[] = [];
    for await (const event of client.stream("/runs/1/events")) seen.push(event.data);
    expect(seen).toEqual(['{"n":1}', '{"n":2}']);
  });

  it("does not retry a 5xx and keeps the request id on the error", async () => {
    const session = new SessionStore(memoryStorage({ access: "t", refresh: null }));
    const fetchImpl = vi.fn(
      async () => new Response(JSON.stringify({ detail: "内部错误" }), { status: 500 }),
    ) as unknown as typeof fetch;
    const client = createApiClient({ baseUrl: "http://api/api", session, fetchImpl });

    await expect(client.request("/runs", { requestId: "req-500" })).rejects.toMatchObject({
      status: 500,
      message: "内部错误",
      requestId: "req-500",
    });
    expect(fetchImpl).toHaveBeenCalledTimes(1);
  });

  it("propagates a caller abort as AbortError instead of a connection error", async () => {
    const session = new SessionStore(memoryStorage({ access: "t", refresh: null }));
    const fetchImpl = vi.fn(
      (_url: string, init?: RequestInit) =>
        new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () => {
            reject(new DOMException("The operation was aborted.", "AbortError"));
          });
        }),
    ) as unknown as typeof fetch;
    const client = createApiClient({ baseUrl: "http://api/api", session, fetchImpl });

    const controller = new AbortController();
    const pending = client.request("/runs", { signal: controller.signal });
    controller.abort();

    await expect(pending).rejects.toMatchObject({ name: "AbortError" });
    expect(fetchImpl).toHaveBeenCalledTimes(1);
  });
});
