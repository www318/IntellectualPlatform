// @vitest-environment jsdom
import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { RunEventItem } from "../../../types";
import type { ChatTurn } from "./chat-stream";
import type { ChatPanelCore } from "./useChatPanelCore";
import { useChatPanelHistory } from "./useChatPanelHistory";

const api = vi.hoisted(() => ({ request: vi.fn() }));

vi.mock("../../api", () => ({ client: { request: api.request } }));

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

function conversation() {
  return {
    id: "conv-1",
    title: "已保存的对话",
    knowledge_base_id: null,
    messages: [
      {
        id: "m1",
        role: "user",
        content: "帮我检查这个问题",
        run_id: "run-1",
        created_at: "2026-12-15T00:00:00Z",
      },
      {
        id: "m2",
        role: "assistant",
        content: "已保存的回答",
        run_id: "run-1",
        created_at: "2026-12-15T00:00:01Z",
      },
    ],
    runs: [{ id: "run-1", status: "completed", answer: "已保存的回答" }],
  };
}

function historyCore(setTurns: (next: ChatTurn[] | ((current: ChatTurn[]) => ChatTurn[])) => void) {
  const setter = vi.fn();
  const ref = <T,>(current: T) => ({ current });
  return {
    setKbId: setter,
    setCurrentFileAttachmentId: setter,
    setDraft: setter,
    setTurns,
    setPendingQuestion: setter,
    setAtBottom: setter,
    activeConversationId: null,
    setActiveConversationId: setter,
    setHistoryOpen: setter,
    setOutlineOpen: setter,
    setHistory: setter,
    setHistoryLoading: setter,
    setHistoryError: setter,
    historyDeletingId: null,
    setHistoryDeletingId: setter,
    setActiveTurnId: setter,
    setTip: setter,
    logRef: ref<HTMLDivElement | null>(null),
    conversationRef: ref<string | null>(null),
    conversationRequestRef: ref(0),
    busyRef: ref(false),
    autoScrollRef: ref(false),
    confirm: vi.fn(),
    chatContext: { clear: vi.fn() },
  } as unknown as ChatPanelCore;
}

async function loadHistory() {
  let turns: ChatTurn[] = [];
  const setTurns = vi.fn((next: ChatTurn[] | ((current: ChatTurn[]) => ChatTurn[])) => {
    turns = typeof next === "function" ? next(turns) : next;
  });
  const core = historyCore(setTurns);
  const { result } = renderHook(() => useChatPanelHistory(core));
  await act(async () => {
    await result.current.loadConversation("conv-1");
  });
  return { turns, setTurns };
}

function eventUrl(after: number): string {
  return `/runs/run-1/events?format=json&after=${after}&limit=500`;
}

describe("useChatPanelHistory event restore", () => {
  beforeEach(() => {
    api.request.mockReset();
  });

  it("replays all event pages so the saved turn keeps its final usage, process and context bill", async () => {
    api.request.mockImplementation(async (path: string) => {
      if (path === "/agent/conversations/conv-1") return conversation();
      if (path === eventUrl(0)) {
        return {
          run_id: "run-1",
          status: "completed",
          events: [
            runEvent("execution.step.started", { step_id: "step-1", tool: "workspace_read" }, 1),
            runEvent(
              "execution.usage.reported",
              { prompt_tokens: 1200, completion_tokens: 300, model: "first-model" },
              2,
            ),
          ],
          next_after: 500,
          terminal: false,
        };
      }
      if (path === eventUrl(500)) {
        return {
          run_id: "run-1",
          status: "completed",
          events: [
            runEvent(
              "execution.step.succeeded",
              { step_id: "step-1", tool: "workspace_read", latency_ms: 321 },
              501,
            ),
            runEvent(
              "execution.usage.reported",
              { prompt_tokens: 1800, completion_tokens: 400, model: "final-model" },
              502,
            ),
            runEvent(
              "execution.context.bill",
              {
                tokens: 2048,
                budget_tokens: 8192,
                truncated: false,
                coverage: "bundle_only",
                model: "final-model",
                sections: [],
              },
              503,
            ),
          ],
          next_after: null,
          terminal: true,
        };
      }
      throw new Error(`unexpected request: ${path}`);
    });

    const { turns } = await loadHistory();
    const assistant = turns.find((turn) => turn.role === "assistant");
    expect(assistant?.usage).toEqual({
      model: "final-model",
      promptTokens: 1800,
      completionTokens: 400,
    });
    expect(assistant?.contextBill?.tokens).toBe(2048);
    expect(assistant?.process?.find((step) => step.id === "step-1")?.status).toBe("completed");
    expect(api.request.mock.calls.map(([path]) => path)).toEqual([
      "/agent/conversations/conv-1",
      eventUrl(0),
      eventUrl(500),
    ]);
  });

  it("stops when next_after does not advance and keeps the events already read", { timeout: 3000 }, async () => {
    api.request.mockImplementation(async (path: string) => {
      if (path === "/agent/conversations/conv-1") return conversation();
      if (path === eventUrl(0)) {
        return {
          run_id: "run-1",
          status: "completed",
          events: [
            runEvent(
              "execution.usage.reported",
              { prompt_tokens: 320, completion_tokens: 80, model: "guarded-model" },
              2,
            ),
          ],
          next_after: 0,
          terminal: false,
        };
      }
      throw new Error(`page cursor did not advance, unexpected request: ${path}`);
    });

    const { turns } = await loadHistory();
    expect(turns.find((turn) => turn.role === "assistant")?.usage).toEqual({
      model: "guarded-model",
      promptTokens: 320,
      completionTokens: 80,
    });
    expect(api.request.mock.calls.map(([path]) => path)).toEqual([
      "/agent/conversations/conv-1",
      eventUrl(0),
    ]);
  });

  it("stops after the page where next_after repeats the current cursor", { timeout: 3000 }, async () => {
    const secondPageUsage = runEvent(
      "execution.usage.reported",
      { prompt_tokens: 640, completion_tokens: 40, model: "last-page-model" },
      505,
    );
    api.request.mockImplementation(async (path: string) => {
      if (path === "/agent/conversations/conv-1") return conversation();
      if (path === eventUrl(0)) {
        return {
          run_id: "run-1",
          status: "completed",
          events: [runEvent("execution.step.started", { step_id: "s1" }, 1)],
          next_after: 500,
          terminal: false,
        };
      }
      if (path === eventUrl(500)) {
        return {
          run_id: "run-1",
          status: "completed",
          events: [secondPageUsage],
          next_after: 500,
          terminal: false,
        };
      }
      throw new Error(`repeated cursor was requested again: ${path}`);
    });

    const { turns } = await loadHistory();
    expect(turns.find((turn) => turn.role === "assistant")?.usage?.promptTokens).toBe(640);
    expect(api.request.mock.calls.map(([path]) => path)).toEqual([
      "/agent/conversations/conv-1",
      eventUrl(0),
      eventUrl(500),
    ]);
  });
});
