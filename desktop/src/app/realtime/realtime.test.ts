import { describe, expect, it } from "vitest";

import { isRetryableRealtimeError, runRealtimeLoop, type RealtimeSource } from "./realtime";

interface Raw {
  id: number;
  terminal?: boolean;
}

function rawSource(
  open: RealtimeSource<{ id: number }, Raw>["open"],
  extra: Partial<RealtimeSource<{ id: number }, Raw>> = {},
): RealtimeSource<{ id: number }, Raw> {
  return {
    key: "test",
    open,
    interpret: (raw) => ({ item: { id: raw.id }, cursor: raw.id, terminal: raw.terminal }),
    keyOf: (item) => item.id,
    retryDelayMs: 0,
    ...extra,
  };
}

function collector() {
  const items: number[] = [];
  const states: string[] = [];
  const errors: string[] = [];
  let terminals = 0;
  let settled = 0;
  let cursor = 0;
  return {
    items,
    states,
    errors,
    get terminals() {
      return terminals;
    },
    get settled() {
      return settled;
    },
    get cursor() {
      return cursor;
    },
    handlers: {
      onItem: (item: { id: number }) => items.push(item.id),
      onConnection: (state: string) => states.push(state),
      onError: (message: string) => errors.push(message),
      onCursor: (next: number) => {
        cursor = next;
      },
      onTerminal: () => {
        terminals += 1;
      },
      onSettled: () => {
        settled += 1;
      },
    },
  };
}

function frames(...values: Raw[]) {
  return (async function* () {
    for (const value of values) yield value;
  })();
}

describe("runRealtimeLoop", () => {
  it("resumes from the cursor and drops replayed duplicate frames", async () => {
    const opens: number[] = [];
    const source = rawSource((after) => {
      opens.push(after);
      return opens.length === 1 ? frames({ id: 1 }, { id: 2 }) : frames({ id: 1 }, { id: 2 }, { id: 3, terminal: true });
    });
    const seen = collector();

    await runRealtimeLoop(source, seen.handlers, new AbortController().signal);

    expect(opens).toEqual([0, 2]);
    expect(seen.items).toEqual([1, 2, 3]);
    expect(seen.terminals).toBe(1);
    expect(seen.states.at(-1)).toBe("closed");
  });

  it("merges the recovery snapshot and stops on its terminal flag", async () => {
    let recoveredAfter = -1;
    const source = rawSource(() => frames({ id: 1 }), {
      recover: async (after) => {
        recoveredAfter = after;
        return { items: [{ id: 2 }], cursor: 2, terminal: true };
      },
    });
    const seen = collector();

    await runRealtimeLoop(source, seen.handlers, new AbortController().signal);

    expect(recoveredAfter).toBe(1);
    expect(seen.items).toEqual([1, 2]);
    expect(seen.terminals).toBe(1);
    expect(seen.states).toContain("polling");
  });

  it("closes without terminal when an empty stream should not spin", async () => {
    let opens = 0;
    const source = rawSource(() => {
      opens += 1;
      return frames();
    }, { stopWhenEmpty: true });
    const seen = collector();

    await runRealtimeLoop(source, seen.handlers, new AbortController().signal);

    expect(opens).toBe(1);
    expect(seen.terminals).toBe(0);
    expect(seen.states.at(-1)).toBe("closed");
  });

  it("stops reconnecting for a one-shot stream", async () => {
    let opens = 0;
    const source = rawSource(() => {
      opens += 1;
      return frames({ id: 1 });
    }, { reconnect: false });
    const seen = collector();

    await runRealtimeLoop(source, seen.handlers, new AbortController().signal);

    expect(opens).toBe(1);
    expect(seen.items).toEqual([1]);
    expect(seen.states.at(-1)).toBe("closed");
  });

  it("leaves the loop on abort", async () => {
    let opens = 0;
    const controller = new AbortController();
    const source = rawSource((_after, signal) => {
      opens += 1;
      return (async function* () {
        await new Promise<void>((resolve) => {
          signal.addEventListener("abort", () => resolve(), { once: true });
        });
      })();
    });
    const seen = collector();

    const running = runRealtimeLoop(source, seen.handlers, controller.signal);
    controller.abort();
    await running;

    expect(opens).toBe(1);
    expect(seen.items).toEqual([]);
  });

  it("retries with a reconnect state after a stream error", async () => {
    let opens = 0;
    const source = rawSource(() => {
      opens += 1;
      return opens === 1
        ? (async function* (): AsyncGenerator<Raw> {
            throw new Error("connection reset");
          })()
        : frames({ id: 1, terminal: true });
    });
    const seen = collector();

    await runRealtimeLoop(source, seen.handlers, new AbortController().signal);

    expect(opens).toBe(2);
    expect(seen.errors).toContain("connection reset");
    expect(seen.states).toContain("reconnecting");
    expect(seen.items).toEqual([1]);
  });

  it("clears the transient error after a successful recovery snapshot", async () => {
    let opens = 0;
    const source = rawSource(
      () => {
        opens += 1;
        return (async function* (): AsyncGenerator<Raw> {
          throw new Error("connection reset");
        })();
      },
      {
        recover: async () => ({
          items: [{ id: 1 }],
          cursor: 1,
          terminal: true,
        }),
      },
    );
    const seen = collector();

    await runRealtimeLoop(source, seen.handlers, new AbortController().signal);

    expect(opens).toBe(1);
    expect(seen.errors).toContain("connection reset");
    expect(seen.errors.at(-1)).toBe("");
    expect(seen.items).toEqual([1]);
    expect(seen.states.at(-1)).toBe("closed");
  });

  it("stops instead of retrying a deterministic 4xx failure", async () => {
    let opens = 0;
    const source = rawSource(() => {
      opens += 1;
      return (async function* (): AsyncGenerator<Raw> {
        throw Object.assign(new Error("会话不存在"), { status: 404 });
      })();
    });
    const seen = collector();

    await runRealtimeLoop(source, seen.handlers, new AbortController().signal);

    // 只尝试一次：404 重试只会反复制造同样的失败请求与控制台报错。
    expect(opens).toBe(1);
    expect(seen.errors).toContain("会话不存在");
    expect(seen.states.at(-1)).toBe("failed");
    expect(seen.states).not.toContain("reconnecting");
    expect(seen.terminals).toBe(0);
  });

  it("still retries a 5xx failure", async () => {
    let opens = 0;
    const source = rawSource(() => {
      opens += 1;
      return opens === 1
        ? (async function* (): AsyncGenerator<Raw> {
            throw Object.assign(new Error("服务暂不可用"), { status: 503 });
          })()
        : frames({ id: 1, terminal: true });
    });
    const seen = collector();

    await runRealtimeLoop(source, seen.handlers, new AbortController().signal);

    expect(opens).toBe(2);
    expect(seen.states).toContain("reconnecting");
    expect(seen.states.at(-1)).toBe("closed");
  });
});

describe("isRetryableRealtimeError", () => {
  it("只重连可能自愈的失败", () => {
    expect(isRetryableRealtimeError(new Error("network down"))).toBe(true);
    expect(isRetryableRealtimeError({ status: 0 })).toBe(true);
    expect(isRetryableRealtimeError({ status: 503 })).toBe(true);
    expect(isRetryableRealtimeError({ status: 408 })).toBe(true);
    expect(isRetryableRealtimeError({ status: 429 })).toBe(true);
    expect(isRetryableRealtimeError({ status: 404 })).toBe(false);
    expect(isRetryableRealtimeError({ status: 403 })).toBe(false);
  });
});
