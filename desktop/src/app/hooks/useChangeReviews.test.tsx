// @vitest-environment jsdom
import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const getSessionDiff = vi.hoisted(() => vi.fn());
vi.mock("../change-reviews-api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../change-reviews-api")>();
  return {
    ...actual,
    getSessionDiff: (...args: unknown[]) => getSessionDiff(...args),
  };
});

import type { SessionDiff } from "../change-reviews-api";
import { useSessionDiff } from "./useChangeReviews";

function diff(sessionId: string): SessionDiff {
  return { sessionId, files: [] } as SessionDiff;
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe("useChangeReviews 参数切换", () => {
  it("参数键变化后立即丢弃旧快照，加载期间不展示上一个会话的数据", async () => {
    let resolveSecond: (value: SessionDiff) => void = () => {};
    getSessionDiff.mockImplementation((id: string) =>
      id === "session-1"
        ? Promise.resolve(diff("session-1"))
        : new Promise<SessionDiff>((resolve) => {
            resolveSecond = resolve;
          }),
    );

    const { result, rerender } = renderHook(
      ({ sessionId }: { sessionId: string }) => useSessionDiff(sessionId),
      { initialProps: { sessionId: "session-1" } },
    );

    await waitFor(() => expect(result.current.data?.sessionId).toBe("session-1"));

    rerender({ sessionId: "session-2" });

    // 新会话的数据尚未返回时，不能把 session-1 的 Diff 展示在 session-2 下。
    expect(result.current.data).toBeNull();
    expect(result.current.loading).toBe(true);

    await act(async () => {
      resolveSecond(diff("session-2"));
    });
    await waitFor(() => expect(result.current.data?.sessionId).toBe("session-2"));
  });

  it("同一参数重载失败时保留上一次数据并暴露错误", async () => {
    getSessionDiff
      .mockResolvedValueOnce(diff("session-1"))
      .mockRejectedValueOnce(new Error("网络中断"));

    const { result } = renderHook(() => useSessionDiff("session-1"));
    await waitFor(() => expect(result.current.data?.sessionId).toBe("session-1"));

    await act(async () => {
      await result.current.reload();
    });

    expect(result.current.data?.sessionId).toBe("session-1");
    expect(result.current.error).toContain("网络中断");
    expect(result.current.loading).toBe(false);
  });
});
