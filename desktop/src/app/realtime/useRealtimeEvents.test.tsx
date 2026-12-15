// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import type { RealtimeSource } from "./realtime";
import { useRealtimeEvents } from "./useRealtimeEvents";

interface RawFrame {
  id: number;
  terminal?: boolean;
}

function source(opens: number[]): RealtimeSource<{ id: number }, RawFrame> {
  let call = 0;
  return {
    key: "stream",
    open: (after) => {
      opens.push(after);
      call += 1;
      if (call === 1) {
        return (async function* () {
          yield { id: 1 };
          yield { id: 2 };
          throw Object.assign(new Error("probe: stream denied"), { status: 403 });
        })();
      }
      return (async function* () {
        yield { id: 2 };
        yield { id: 3, terminal: true };
      })();
    },
    interpret: (raw) => ({ item: { id: raw.id }, cursor: raw.id, terminal: raw.terminal }),
    keyOf: (item) => item.id,
    retryDelayMs: 0,
  };
}

afterEach(() => {
  cleanup();
});

describe("useRealtimeEvents manual reconnect", () => {
  it("keeps the existing reset-from-zero behavior by default", async () => {
    const opens: number[] = [];
    const stream = source(opens);
    const { result } = renderHook(() => useRealtimeEvents(stream));

    await waitFor(() => expect(result.current.connection).toBe("failed"));
    expect(result.current.items.map((item) => item.id)).toEqual([1, 2]);

    act(() => result.current.reconnect());
    await waitFor(() => expect(result.current.terminal).toBe(true));

    expect(opens).toEqual([0, 0]);
    expect(result.current.items.map((item) => item.id)).toEqual([2, 3]);
  });

  it("can retain events and resume from the existing cursor", async () => {
    const opens: number[] = [];
    const stream = source(opens);
    const { result } = renderHook(() =>
      useRealtimeEvents(stream, { resumeOnReconnect: true }),
    );

    await waitFor(() => expect(result.current.connection).toBe("failed"));
    expect(result.current.items.map((item) => item.id)).toEqual([1, 2]);

    act(() => result.current.reconnect());
    expect(result.current.items.map((item) => item.id)).toEqual([1, 2]);
    await waitFor(() => expect(result.current.terminal).toBe(true));

    expect(opens).toEqual([0, 2]);
    expect(result.current.items.map((item) => item.id)).toEqual([1, 2, 3]);
  });
});
