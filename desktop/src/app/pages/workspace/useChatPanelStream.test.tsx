// @vitest-environment jsdom
import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { RunEventItem } from "../../../types";
import type { ChatTurn } from "./chat-stream";
import type { ChatPanelCore } from "./useChatPanelCore";
import { useChatPanelStream } from "./useChatPanelStream";

const api = vi.hoisted(() => ({ request: vi.fn() }));

vi.mock("../../api", () => ({ client: { request: api.request } }));
vi.mock("./chat-panel-utils", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./chat-panel-utils")>();
  return { ...actual, sleep: vi.fn(async () => undefined) };
});

function runEvent(
  eventType: string,
  payload: Record<string, unknown>,
  aggregateVersion: number,
): RunEventItem {
  return {
    event_id: `event-${aggregateVersion}`,
    event_type: eventType,
    tenant_id: "tenant-1",
    source: "agent",
    aggregate_id: "run-1",
    aggregate_version: aggregateVersion,
    occurred_at: "2026-12-15T00:00:00Z",
    payload,
  };
}

function core(
  turns: ChatTurn[],
  setTurns: (next: ChatTurn[] | ((current: ChatTurn[]) => ChatTurn[])) => void,
  turnTokenRef: { current: number },
): ChatPanelCore {
  const setter = vi.fn();
  const ref = <T,>(current: T) => ({ current });
  return {
    approvalBusyId: null,
    setApprovalBusyId: setter,
    agents: [],
    models: [],
    kbId: null,
    agentId: "agent-1",
    permissionMode: "default",
    modelAuto: true,
    modelProfileId: "",
    modelsLoaded: true,
    refreshModels: vi.fn(),
    memoryExtraction: false,
    callLimit: null,
    skillMode: "auto",
    skillIds: [],
    setDraft: setter,
    turns,
    setTurns,
    setBusy: setter,
    pendingQuestion: null,
    setPendingQuestion: setter,
    setStartedAt: setter,
    setElapsedSec: setter,
    setActiveConversationId: setter,
    abortRef: ref<AbortController | null>(null),
    conversationRef: ref<string | null>(null),
    turnTokenRef,
    busyRef: ref(false),
    autoScrollRef: ref(false),
    pendingEventsRef: ref(new Map()),
    flushHandleRef: ref<number | null>(null),
  } as unknown as ChatPanelCore;
}

function statefulTurns(initial: ChatTurn[]) {
  let turns = initial;
  const setTurns = vi.fn((next: ChatTurn[] | ((current: ChatTurn[]) => ChatTurn[])) => {
    turns = typeof next === "function" ? next(turns) : next;
  });
  return { get: () => turns, setTurns };
}

describe("useChatPanelStream event polling", () => {
  beforeEach(() => {
    api.request.mockReset();
  });

  it("drains the remaining event pages before finishing a run that became completed", async () => {
    api.request.mockImplementation(async (path: string) => {
      if (path === "/runs/run-1/events?format=json&after=0&limit=200") {
        return {
          events: [
            runEvent("execution.step.started", { step_id: "step-1", tool: "workspace_read" }, 1),
            runEvent(
              "execution.usage.reported",
              { prompt_tokens: 1200, completion_tokens: 300, model: "first-model" },
              2,
            ),
          ],
          next_after: 200,
          terminal: false,
        };
      }
      if (path === "/runs/run-1/events?format=json&after=200&limit=500") {
        return {
          events: [
            runEvent(
              "execution.step.succeeded",
              { step_id: "step-1", tool: "workspace_read", latency_ms: 321 },
              201,
            ),
            runEvent(
              "execution.usage.reported",
              { prompt_tokens: 1800, completion_tokens: 400, model: "final-model" },
              202,
            ),
          ],
          next_after: null,
          terminal: true,
        };
      }
      if (path === "/agent/runs/run-1") {
        return { id: "run-1", status: "completed", answer: "已完成的答案" };
      }
      throw new Error(`unexpected request: ${path}`);
    });

    const state = statefulTurns([
      {
        id: "assistant-1",
        role: "assistant",
        text: "",
        streaming: true,
        runId: "run-1",
        createdAt: Date.now() - 1000,
      },
    ]);
    const turnTokenRef = { current: 7 };
    const { result } = renderHook(() => useChatPanelStream(core(state.get(), state.setTurns, turnTokenRef)));

    await act(async () => {
      await result.current.pollRunCompletion("run-1", "assistant-1", 7);
    });

    const assistant = state.get()[0];
    expect(assistant.streaming).toBe(false);
    expect(assistant.text).toBe("已完成的答案");
    expect(assistant.usage).toEqual({
      model: "final-model",
      promptTokens: 1800,
      completionTokens: 400,
    });
    expect(assistant.process?.find((step) => step.id === "step-1")?.status).toBe("completed");
    expect(api.request.mock.calls.map(([path]) => path)).toEqual([
      "/runs/run-1/events?format=json&after=0&limit=200",
      "/agent/runs/run-1",
      "/runs/run-1/events?format=json&after=200&limit=500",
    ]);
  });

  it("uses every event page while polling a turn that is waiting for approval", async () => {
    api.request.mockImplementation(async (path: string) => {
      if (
        path.startsWith("/runs/run-1/events") &&
        path.includes("after=0&")
      ) {
        return {
          events: [
            runEvent("execution.step.started", { step_id: "step-1", tool: "workspace_read" }, 1),
            runEvent(
              "execution.usage.reported",
              { prompt_tokens: 200, completion_tokens: 50, model: "first-model" },
              2,
            ),
          ],
          next_after: 500,
          terminal: false,
        };
      }
      if (path === "/runs/run-1/events?format=json&after=500&limit=500") {
        return {
          events: [
            runEvent(
              "execution.step.succeeded",
              { step_id: "step-1", tool: "workspace_read", latency_ms: 123 },
              501,
            ),
            runEvent(
              "execution.usage.reported",
              { prompt_tokens: 640, completion_tokens: 40, model: "final-model" },
              502,
            ),
          ],
          next_after: null,
          terminal: true,
        };
      }
      if (path === "/agent/runs/run-1") {
        return { id: "run-1", status: "waiting_approval" };
      }
      if (path === "/tool-approvals/approval-1") {
        return { id: "approval-1", run_id: "run-1", status: "pending" };
      }
      throw new Error(`unexpected request: ${path}`);
    });

    const state = statefulTurns([
      {
        id: "assistant-1",
        role: "assistant",
        text: "",
        streaming: true,
        runId: "run-1",
        waitingApproval: true,
        approvalId: "approval-1",
      },
    ]);
    const turnTokenRef = { current: 1 };
    const { unmount } = renderHook(() =>
      useChatPanelStream(core(state.get(), state.setTurns, turnTokenRef)),
    );

    await waitFor(() => {
      expect(state.get()[0].usage).toEqual({
        model: "final-model",
        promptTokens: 640,
        completionTokens: 40,
      });
    });
    expect(state.get()[0].process?.find((step) => step.id === "step-1")?.status).toBe("completed");
    expect(api.request.mock.calls.map(([path]) => path)).toContain(
      "/runs/run-1/events?format=json&after=500&limit=500",
    );
    unmount();
  });
});
