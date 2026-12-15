// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const request = vi.fn();
const navigate = vi.fn();
interface CapturedSource {
  recover?: (after: number, signal: AbortSignal) => Promise<{
    items: Array<Record<string, unknown>>;
    cursor: number;
    terminal?: boolean;
  }>;
}
const realtime = vi.hoisted(() => ({ source: null as CapturedSource | null }));

vi.mock("../api", () => ({
  client: { request: (...args: unknown[]) => request(...args) },
  getControlTask: () => Promise.reject(new Error("control task unavailable")),
  getControlTaskEvents: (taskId: string, after = 0, signal?: AbortSignal) =>
    request(`/task-control/tasks/${encodeURIComponent(taskId)}/events?after=${after}`, { signal }),
  answerControlTask: vi.fn(),
  cancelControlTask: vi.fn(),
  resumeControlTask: vi.fn(),
}));
vi.mock("../router", () => ({ useNavigate: () => navigate, goBack: vi.fn() }));
vi.mock("../realtime/useRealtimeEvents", () => ({
  useRealtimeEvents: (source: CapturedSource) => {
    realtime.source = source;
    return {
      items: [],
      connection: "idle",
      error: "",
      cursor: 0,
      terminal: false,
      reconnect: vi.fn(),
    };
  },
}));

const { RunDetailPage } = await import("./RunDetailPage");

const detail = {
  id: "run-1",
  question: "恢复后的执行事件",
  status: "completed",
  answer: "完成",
  error: "",
  created_at: "2026-12-15T01:30:00Z",
  updated_at: "2026-12-15T01:31:00Z",
  conversation_id: null,
  permission_mode: "default",
  steps: [],
};

function mockRunDetail() {
  request.mockImplementation(async (path: unknown) => {
    const url = String(path);
    if (url === "/agent/runs/run-1") return detail;
    if (url === "/runs/run-1/changes") return { run_id: "run-1", status: "none", files: [] };
    if (url === "/runs/run-1/deliveries") return [];
    throw new Error(`未预期的请求 ${url}`);
  });
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  realtime.source = null;
});

describe("RunDetailPage timeline recovery", () => {
  it("walks every page of a terminal control-task snapshot before finishing recovery", async () => {
    mockRunDetail();
    const firstPage = Array.from({ length: 200 }, (_, index) => ({
      event_id: `evt-${index + 4}`,
      event_type: "step.completed",
      aggregate_version: index + 4,
      occurred_at: "2026-12-15T01:30:04Z",
      payload: {},
    }));
    const lastPage = [204, 205].map((sequence) => ({
      event_id: `evt-${sequence}`,
      event_type: "step.completed",
      aggregate_version: sequence,
      occurred_at: "2026-12-15T01:30:05Z",
      payload: {},
    }));
    const page = (events: unknown[], nextAfter: number | null) => ({
      task_id: "run-1",
      status: "completed",
      events,
      next_after: nextAfter,
      terminal: true,
      sse_url: `/api/runs/run-1/events?after=${nextAfter ?? ""}`,
    });
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === "/agent/runs/run-1") return detail;
      if (url === "/runs/run-1/changes") return { run_id: "run-1", status: "none", files: [] };
      if (url === "/runs/run-1/deliveries") return [];
      if (url === "/task-control/tasks/run-1/events?after=3") return page(firstPage, 203);
      if (url === "/task-control/tasks/run-1/events?after=203") return page(lastPage, 205);
      if (url === "/task-control/tasks/run-1/events?after=205") return page([], null);
      throw new Error(`未预期的请求 ${url}`);
    });

    render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });

    const source = realtime.source;
    expect(source?.recover).toBeTypeOf("function");
    const signal = new AbortController().signal;
    const recovered = await source!.recover!(3, signal);

    expect(recovered.cursor).toBe(205);
    expect(recovered.terminal).toBe(true);
    expect(recovered.items).toHaveLength(202);
    expect(recovered.items.slice(0, 2).map((item) => item.aggregate_version)).toEqual([4, 5]);
    expect(recovered.items[199].aggregate_version).toBe(203);
    expect(recovered.items[200].aggregate_version).toBe(204);
    expect(recovered.items[201].aggregate_version).toBe(205);
    expect(request).toHaveBeenCalledWith("/task-control/tasks/run-1/events?after=3", { signal });
    expect(request).toHaveBeenCalledWith("/task-control/tasks/run-1/events?after=203", { signal });
    expect(request).toHaveBeenCalledWith("/task-control/tasks/run-1/events?after=205", { signal });
  });
});
