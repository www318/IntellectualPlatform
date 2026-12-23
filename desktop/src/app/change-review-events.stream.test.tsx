// @vitest-environment jsdom
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { SessionEventFrame } from "./change-reviews-api";

const streamSessionEvents = vi.hoisted(() => vi.fn());

vi.mock("./change-reviews-api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./change-reviews-api")>();
  return { ...actual, streamSessionEvents };
});

const { useChangeReviewEventStream } = await import("./change-review-events");

function frame(sequence: number, type: string): SessionEventFrame {
  return {
    sequence,
    type,
    payload: {},
    createdAt: "2026-12-04T00:00:00Z",
  };
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("Change Review event stream reconnect", () => {
  it("keeps received events and resumes from the last sequence after a manual reconnect", async () => {
    const opens: Array<{ after?: number; timeout?: number }> = [];
    let call = 0;
    streamSessionEvents.mockImplementation(
      (_sessionId: string, options: { after?: number; timeout?: number } = {}) => {
        opens.push({ after: options.after, timeout: options.timeout });
        call += 1;
        if (call === 1) {
          return (async function* () {
            yield frame(1, "execution.step.started");
            yield frame(2, "execution.step.succeeded");
            throw Object.assign(new Error("probe: change review event stream denied"), {
              status: 403,
            });
          })();
        }
        return (async function* () {
          // 重连即使重放边界上的旧帧，也不能在界面重复出现。
          yield frame(2, "execution.step.succeeded");
          yield frame(3, "execution.run.succeeded");
        })();
      },
    );

    const { result } = renderHook(() =>
      useChangeReviewEventStream("session-1", { retryDelayMs: 5 }),
    );

    await waitFor(() => expect(result.current.connection).toBe("error"));
    expect(result.current.events.map((event) => event.sequence)).toEqual([1, 2]);
    expect(result.current.lastSequence).toBe(2);
    expect(result.current.error).toBe("probe: change review event stream denied");

    act(() => result.current.reconnect());

    expect(result.current.events.map((event) => event.sequence)).toEqual([1, 2]);
    expect(result.current.lastSequence).toBe(2);
    await waitFor(() => expect(result.current.terminal).toBe(true));
    expect(opens.map((entry) => entry.after)).toEqual([0, 2]);
    expect(result.current.events.map((event) => event.sequence)).toEqual([1, 2, 3]);
    expect(result.current.lastSequence).toBe(3);
    expect(result.current.error).toBe("");
  });
});
