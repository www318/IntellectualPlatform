import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AgentStreamEvent } from "./api";

/**
 * 传输核心的接线测试：web 的 `api.ts` 只负责把 localStorage 令牌、匿名端点与
 * Agent 事件流接到 `@ipx/ui-contract` 的共享客户端上，传输行为本身由
 * `packages/ui-contract/src/transport/http.test.ts` 覆盖。
 *
 * 每个用例都重新加载模块：SessionStore 的 hydrate 只做一次，必须给它一块干净的
 * localStorage。fetch 一律用假实现，并在模块加载之后才替换——真实客户端每次调用
 * 才解析 `globalThis.fetch`（演示模式会在首屏前替换 `window.fetch`）。
 */

/** 浏览器 localStorage 的内存替身：测试跑在 node 环境，没有真实存储。 */
function fakeLocalStorage(initial: Record<string, string> = {}): Storage {
  const items = new Map(Object.entries(initial));
  return {
    get length() {
      return items.size;
    },
    clear() {
      items.clear();
    },
    getItem(key: string) {
      return items.get(key) ?? null;
    },
    key(index: number) {
      return [...items.keys()][index] ?? null;
    },
    removeItem(key: string) {
      items.delete(key);
    },
    setItem(key: string, value: string) {
      items.set(key, value);
    },
  };
}

function jsonResponse(payload: unknown, status = 200): Response {
  return new Response(JSON.stringify(payload), { status, headers: { "Content-Type": "application/json" } });
}

/** 把整段 SSE 文本切成小块推入流：帧边界落在块中间，解析器必须自己拼回来。 */
function sseResponse(body: string, chunkSize = 7): Response {
  const encoder = new TextEncoder();
  return new Response(
    new ReadableStream({
      start(controller) {
        for (let offset = 0; offset < body.length; offset += chunkSize) {
          controller.enqueue(encoder.encode(body.slice(offset, offset + chunkSize)));
        }
        controller.close();
      },
    }),
    { status: 200, headers: { "Content-Type": "text/event-stream" } },
  );
}

function authOf(init?: RequestInit): string | null {
  return new Headers(init?.headers).get("Authorization");
}

async function loadApi() {
  vi.resetModules();
  return import("./api");
}

beforeEach(() => {
  vi.stubGlobal("localStorage", fakeLocalStorage());
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("session backed by localStorage", () => {
  it("hydrates the persisted tokens before the first request", async () => {
    vi.stubGlobal(
      "localStorage",
      fakeLocalStorage({ ipx_token: "stored", ipx_refresh_token: "stored-refresh" }),
    );
    const { api, session } = await loadApi();

    // 首屏同步读到的就是 localStorage 里的令牌。
    expect(session.token()).toBe("stored");
    expect(session.refreshToken()).toBe("stored-refresh");

    const seen: Array<string | null> = [];
    vi.stubGlobal("fetch", async (_url: string, init?: RequestInit) => {
      seen.push(authOf(init));
      return jsonResponse({ id: "user-1" });
    });

    await api.me();
    expect(seen).toEqual(["Bearer stored"]);
  });

  it("persists a login and hands it to a request issued in the same tick", async () => {
    const { api, session } = await loadApi();
    const seen: Array<string | null> = [];
    vi.stubGlobal("fetch", async (_url: string, init?: RequestInit) => {
      seen.push(authOf(init));
      return jsonResponse({ id: "user-1" });
    });

    session.set("access-1", "acme", "refresh-1");
    expect(session.token()).toBe("access-1");
    expect(session.tenantSlug()).toBe("acme");
    expect(session.refreshToken()).toBe("refresh-1");

    // 登录后紧接着的 api.me() 与 session.set 在同一个事件循环里：内存副本必须已经是新值。
    await api.me();
    expect(seen).toEqual(["Bearer access-1"]);
  });

  it("drops both tokens on logout", async () => {
    const { api, session } = await loadApi();
    const seen: Array<string | null> = [];
    vi.stubGlobal("fetch", async (_url: string, init?: RequestInit) => {
      seen.push(authOf(init));
      return jsonResponse({ id: "user-1" });
    });

    session.set("access-1", "acme", "refresh-1");
    await api.me();
    session.clear();
    await api.me();

    expect(session.token()).toBeNull();
    expect(session.refreshToken()).toBeNull();
    expect(seen).toEqual(["Bearer access-1", null]);
  });

  it("hands a second login to the client without a reload", async () => {
    const { api, session } = await loadApi();
    const seen: Array<string | null> = [];
    vi.stubGlobal("fetch", async (_url: string, init?: RequestInit) => {
      seen.push(authOf(init));
      return jsonResponse({ id: "user-1" });
    });

    session.set("access-1", "acme", "refresh-1");
    await api.me(); // 第一次请求完成 hydrate，客户端此后读的是内存副本。
    session.clear();
    session.set("access-2", "acme", "refresh-2");
    await api.me();

    expect(seen).toEqual(["Bearer access-1", "Bearer access-2"]);
  });

  it("keeps the persisted refresh token when a refresh returns only an access token", async () => {
    const { api, session } = await loadApi();
    session.set("stale", undefined, "refresh-1");

    vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
      if (url.endsWith("/auth/refresh")) return jsonResponse({ access_token: "fresh" });
      return authOf(init) === "Bearer stale" ? jsonResponse({ detail: "expired" }, 401) : jsonResponse({ id: "user-1" });
    });

    await api.me();
    expect(session.token()).toBe("fresh");
    expect(session.refreshToken()).toBe("refresh-1");
  });
});

describe("api transport", () => {
  it("refreshes once for concurrent 401s", async () => {
    const { api, session } = await loadApi();
    session.set("stale", undefined, "refresh-1");

    let refreshCalls = 0;
    const seen: Array<string | null> = [];
    vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
      if (url.endsWith("/auth/refresh")) {
        refreshCalls += 1;
        return jsonResponse({ access_token: "fresh", refresh_token: "refresh-2" });
      }
      const auth = authOf(init);
      seen.push(auth);
      return auth === "Bearer stale" ? jsonResponse({ detail: "expired" }, 401) : jsonResponse([]);
    });

    // 四条并行的面板请求只应触发一次刷新，然后各自带着新令牌重试。
    await Promise.all([api.knowledgeBases(), api.agents(), api.tools(), api.memories()]);

    expect(refreshCalls).toBe(1);
    expect(session.token()).toBe("fresh");
    expect(session.refreshToken()).toBe("refresh-2");
    expect(seen.filter((auth) => auth === "Bearer stale")).toHaveLength(4);
    expect(seen.filter((auth) => auth === "Bearer fresh")).toHaveLength(4);
  });

  it("returns to login once when the refresh is rejected", async () => {
    const { api, ApiError, onUnauthorized, session } = await loadApi();
    session.set("stale", undefined, "refresh-1");
    const onExpired = vi.fn();
    onUnauthorized(onExpired);

    vi.stubGlobal("fetch", async (url: string) =>
      jsonResponse({ detail: url.endsWith("/auth/refresh") ? "refresh revoked" : "Invalid or expired access token" }, 401),
    );

    const error = await api.me().catch((cause: unknown) => cause);
    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 401, message: "Invalid or expired access token" });
    expect(onExpired).toHaveBeenCalledTimes(1);
  });

  it("aborts a slow request with the 30 second default timeout", async () => {
    const { api, ApiError } = await loadApi();
    const fetchImpl = vi.fn(
      (_url: string, init?: RequestInit) =>
        new Promise<Response>((_resolve, reject) => {
          init?.signal?.addEventListener("abort", () => reject(new Error("aborted")));
        }),
    );
    vi.stubGlobal("fetch", fetchImpl);

    vi.useFakeTimers();
    const settled = api.me().catch((cause: unknown) => cause);
    await vi.advanceTimersByTimeAsync(30_001);
    const error = await settled;

    expect(error).toBeInstanceOf(ApiError);
    expect(error).toMatchObject({ status: 0, message: "请求超时（30 秒）" });
    expect(fetchImpl).toHaveBeenCalledTimes(1);
  });

  it("does not abort long-running endpoints at the default timeout", async () => {
    const { api } = await loadApi();
    let resolveFetch: (value: Response) => void = () => undefined;
    const fetchImpl = vi.fn(
      (_url: string, init?: RequestInit) =>
        new Promise<Response>((resolve, reject) => {
          resolveFetch = resolve;
          init?.signal?.addEventListener("abort", () => reject(new Error("aborted")));
        }),
    );
    vi.stubGlobal("fetch", fetchImpl);

    vi.useFakeTimers();
    const settled = api.askAgent("kb-1", { question: "q" }).catch((cause: unknown) => cause);
    await vi.advanceTimersByTimeAsync(60_001);
    expect(fetchImpl.mock.calls[0][1]?.signal?.aborted).toBe(false);

    resolveFetch(jsonResponse({ run_id: "r1" }));
    await expect(settled).resolves.toMatchObject({ run_id: "r1" });
  });

  it("keeps login, register and pairing redemption anonymous", async () => {
    const { api, session } = await loadApi();
    session.set("stale", undefined, "refresh-1");

    let refreshCalls = 0;
    const seen: Array<{ url: string; auth: string | null }> = [];
    vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
      if (url.endsWith("/auth/refresh")) refreshCalls += 1;
      seen.push({ url, auth: authOf(init) });
      return jsonResponse({ detail: "邮箱或密码错误" }, 401);
    });

    const rejected = { status: 401, message: "邮箱或密码错误" };
    await expect(api.login({ email: "a@b.c", password: "x", tenant_slug: "acme" })).rejects.toMatchObject(rejected);
    await expect(
      api.register({ tenant_name: "Acme", name: "A", email: "a@b.c", password: "x" }),
    ).rejects.toMatchObject(rejected);
    await expect(api.redeemPairingCode("code-1")).rejects.toMatchObject(rejected);

    expect(seen.map((call) => call.url)).toEqual([
      "/api/auth/login",
      "/api/auth/register",
      "/api/auth/pairing-codes/redeem",
    ]);
    expect(seen.every((call) => call.auth === null)).toBe(true);
    expect(refreshCalls).toBe(0);
  });

  it("turns a non-2xx detail into ApiError", async () => {
    const { api } = await loadApi();
    vi.stubGlobal("fetch", async () => jsonResponse({ detail: "文档不存在" }, 404));
    await expect(api.knowledgeBases()).rejects.toMatchObject({ status: 404, message: "文档不存在" });

    // FastAPI 的校验错误是数组：消息必须是可读文本，不能把数组直接塞进 message。
    vi.stubGlobal("fetch", async () => jsonResponse({ detail: [{ loc: ["body", "name"], msg: "field required" }] }, 422));
    await expect(api.createKnowledgeBase({ name: "" })).rejects.toMatchObject({
      status: 422,
      message: '[{"loc":["body","name"],"msg":"field required"}]',
    });
  });

  it("posts uploads as multipart and resolves a 204 delete as null", async () => {
    const { api } = await loadApi();
    let uploadInit: RequestInit | undefined;
    vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
      if (url.endsWith("/auth/me/avatar")) {
        uploadInit = init;
        return jsonResponse({ id: "user-1" });
      }
      return new Response(null, { status: 204 });
    });

    await api.uploadAvatar(new File(["avatar"], "a.png", { type: "image/png" }));
    expect(uploadInit?.body).toBeInstanceOf(FormData);
    expect(new Headers(uploadInit?.headers).get("Content-Type")).toBeNull();

    await expect(api.deleteMemory("memory-1")).resolves.toBeNull();
  });
});

describe("streamAgent", () => {
  it("parses SSE frames across chunk boundaries and skips heartbeats", async () => {
    const { session, streamAgent } = await loadApi();
    session.set("access-1", undefined, "refresh-1");

    let streamInit: RequestInit | undefined;
    vi.stubGlobal("fetch", async (_url: string, init?: RequestInit) => {
      streamInit = init;
      return sseResponse(
        [
          "retry: 3000\n\n",
          'event: run\ndata: {"run_id":"run-1","conversation_id":"conv-1"}\n\n',
          ": keep-alive\n\n",
          'event: plan\r\ndata: {"steps":[{"step_id":"s1","tool":"search"}]}\r\n\r\n',
          'event: answer\ndata: {"answer":\ndata: "你好","citations":[]}\n\n',
          'id: 7\nevent: done\ndata: {"status":"succeeded"}\n\n',
          // 结尾没有空行：流关闭时的残留帧也要解析。
          'event: delta\ndata: {"text":"tail"}',
        ].join(""),
      );
    });

    const events: AgentStreamEvent[] = [];
    await streamAgent("kb 1", { question: "为什么" }, (event) => events.push(event));

    expect(events.map((event) => event.type)).toEqual(["run", "plan", "answer", "done", "delta"]);
    expect(events[0]).toMatchObject({ run_id: "run-1", conversation_id: "conv-1" });
    expect(events[1].steps).toEqual([{ step_id: "s1", tool: "search" }]);
    expect(events[2]).toMatchObject({ answer: "你好", citations: [] });
    expect(events[4]).toMatchObject({ text: "tail" });

    const headers = new Headers(streamInit?.headers);
    expect(streamInit?.method).toBe("POST");
    expect(streamInit?.body).toBe(JSON.stringify({ question: "为什么" }));
    expect(headers.get("Authorization")).toBe("Bearer access-1");
    expect(headers.get("Content-Type")).toBe("application/json");
    expect(headers.get("Accept")).toBe("text/event-stream");
  });

  it("refreshes the token once when the stream opens with a 401", async () => {
    const { session, streamAgent } = await loadApi();
    session.set("stale", undefined, "refresh-1");

    let refreshCalls = 0;
    vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
      if (url.endsWith("/auth/refresh")) {
        refreshCalls += 1;
        return jsonResponse({ access_token: "fresh" });
      }
      if (authOf(init) !== "Bearer fresh") return jsonResponse({ detail: "expired" }, 401);
      return sseResponse('event: done\ndata: {"status":"succeeded"}\n\n', 16);
    });

    const events: AgentStreamEvent[] = [];
    await streamAgent("kb-1", { question: "q" }, (event) => events.push(event));

    expect(refreshCalls).toBe(1);
    expect(session.token()).toBe("fresh");
    expect(events.map((event) => event.type)).toEqual(["done"]);
  });

  it("stops with AbortError when the caller cancels mid-stream", async () => {
    const { session, streamAgent } = await loadApi();
    session.set("access-1", undefined, "refresh-1");

    const controller = new AbortController();
    vi.stubGlobal("fetch", async (_url: string, init?: RequestInit) => {
      const encoder = new TextEncoder();
      return new Response(
        new ReadableStream({
          start(stream) {
            stream.enqueue(encoder.encode('event: run\ndata: {"run_id":"run-1"}\n\n'));
            init?.signal?.addEventListener("abort", () => {
              stream.error(new DOMException("The operation was aborted.", "AbortError"));
            });
          },
        }),
        { status: 200, headers: { "Content-Type": "text/event-stream" } },
      );
    });

    const events: AgentStreamEvent[] = [];
    const pending = streamAgent(
      "kb-1",
      { question: "q" },
      (event) => {
        events.push(event);
        controller.abort();
      },
      controller.signal,
    );

    await expect(pending).rejects.toMatchObject({ name: "AbortError" });
    expect(events.map((event) => event.type)).toEqual(["run"]);
  });
});
