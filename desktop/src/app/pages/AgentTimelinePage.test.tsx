// @vitest-environment jsdom
import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const request = vi.fn();
const navigate = vi.fn();

vi.mock("../api", () => ({
  client: { request: (...args: unknown[]) => request(...args) },
}));
vi.mock("../router", () => ({ useNavigate: () => navigate }));
vi.mock("../realtime/useRealtimeEvents", () => ({
  useRealtimeEvents: () => ({
    items: [],
    connection: "idle",
    error: "",
    cursor: 0,
    terminal: false,
    reconnect: vi.fn(),
  }),
}));

const { AgentTimelinePage } = await import("./AgentTimelinePage");

const summary = {
  id: "supervisor-1",
  question: "[修复闭环] 源 QA run：B02 验收失败",
  status: "partial",
  created_at: "2026-12-15T01:30:04Z",
  updated_at: "2026-12-15T01:31:11Z",
  conversation_id: null,
  agent_id: null,
  agent_name: null,
  knowledge_base_id: "kb-1",
  knowledge_base_name: "全部知识库",
  step_count: 0,
  model: "平台默认模型",
};

function mockTimeline() {
  request.mockImplementation(async (path: unknown) => {
    const url = String(path);
    if (url === "/agent/runs?limit=50") return [summary];
    if (url === "/agent/runs/supervisor-1") return { ...summary, steps: [], answer: null, error: null };
    if (url === "/agent/runs/supervisor-1/tool-executions") {
      return { run_id: "supervisor-1", executions: [], uncertain_count: 0 };
    }
    if (url === "/costs?limit=200") return [];
    throw new Error(`未预期的请求 ${url}`);
  });
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  vi.useRealTimers();
});

describe("AgentTimelinePage run status", () => {
  it("uses the run outcome label for the selected partial run and its empty-activity text", async () => {
    mockTimeline();
    render(<AgentTimelinePage runId="supervisor-1" />);

    expect(await screen.findByText(/已结束 · 部分完成/)).toBeTruthy();
    expect(document.querySelector(".agent-timeline-actions .chip")?.textContent).toBe("部分完成");
    expect(document.querySelector(".agent-current-text")?.textContent).toBe("已结束 · 部分完成");
    expect(document.querySelector(".agent-current-state")?.textContent).toBe("事件流已结束");
    expect(screen.queryByText("存在缺口")).toBeNull();
  });

  it("refreshes a running run every eight seconds and shows its new outcome", async () => {
    vi.useFakeTimers();
    let status = "running";
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === "/agent/runs?limit=50") return [{ ...summary, status }];
      if (url === "/agent/runs/supervisor-1") {
        return { ...summary, status, steps: [], answer: null, error: null };
      }
      if (url === "/agent/runs/supervisor-1/tool-executions") {
        return { run_id: "supervisor-1", executions: [], uncertain_count: 0 };
      }
      if (url === "/costs?limit=200") return [];
      throw new Error(`未预期的请求 ${url}`);
    });

    render(<AgentTimelinePage runId="supervisor-1" />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(document.querySelector(".agent-timeline-actions .chip")?.textContent).toBe("运行中");
    expect(document.querySelector(".agent-current-state")?.textContent).toBe("实时刷新中");
    expect(screen.getByText(/运行中每 8 秒刷新/)).toBeTruthy();
    const listCalls = () =>
      request.mock.calls.filter(([path]) => path === "/agent/runs?limit=50").length;
    const detailCalls = () =>
      request.mock.calls.filter(([path]) => path === "/agent/runs/supervisor-1").length;
    expect(listCalls()).toBe(1);
    expect(detailCalls()).toBe(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(7_999);
    });
    expect(listCalls()).toBe(1);

    status = "completed";
    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(listCalls()).toBe(2);
    expect(detailCalls()).toBe(2);
    expect(document.querySelector(".agent-timeline-actions .chip")?.textContent).toBe("已完成");
    expect(document.querySelector(".agent-current-text")?.textContent).toBe("已结束 · 已完成");
    expect(document.querySelector(".agent-current-state")?.textContent).toBe("事件流已结束");

    // Once the run is terminal, the active-run refresh stops.
    await act(async () => {
      await vi.advanceTimersByTimeAsync(8_000);
    });
    expect(listCalls()).toBe(2);
    expect(detailCalls()).toBe(2);
  });

  it("does not start the eight-second refresh for a terminal run", async () => {
    vi.useFakeTimers();
    mockTimeline();
    render(<AgentTimelinePage runId="supervisor-1" />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    const calls = request.mock.calls.length;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(8_000);
    });
    expect(request.mock.calls.length).toBe(calls);
  });
});
