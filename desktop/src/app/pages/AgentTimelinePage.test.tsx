// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const request = vi.fn();
const navigate = vi.fn();
interface CapturedSource {
  reconnect?: boolean;
  recover?: (after: number, signal: AbortSignal) => Promise<{
    items: Array<Record<string, unknown>>;
    cursor: number;
    terminal?: boolean;
  }>;
}
const realtime = vi.hoisted(() => ({
  source: null as CapturedSource | null,
  items: [] as Array<Record<string, unknown>>,
  connection: "idle" as string,
  error: "",
  reconnect: vi.fn(),
}));

vi.mock("../api", () => ({
  client: { request: (...args: unknown[]) => request(...args) },
  getControlTaskEvents: (taskId: string, after = 0) =>
    request(`/task-control/tasks/${encodeURIComponent(taskId)}/events?after=${after}`),
}));
vi.mock("../router", () => ({ useNavigate: () => navigate }));
vi.mock("../realtime/useRealtimeEvents", () => ({
  useRealtimeEvents: (source: CapturedSource) => {
    realtime.source = source;
    return {
      items: realtime.items,
      connection: realtime.connection,
      error: realtime.error,
      cursor: 0,
      terminal: false,
      reconnect: realtime.reconnect,
    };
  },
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
  agent_name: "Knowledge Assistant",
  knowledge_base_id: "kb-1",
  knowledge_base_name: "UX31 Seed",
  step_count: 0,
  model: "deepseek-flash",
};

function mockTimeline() {
  request.mockImplementation(async (path: unknown) => {
    const url = String(path);
    if (url === "/agent/runs?limit=50") return [summary];
    if (url === "/agent/runs/supervisor-1") return { ...summary, steps: [], answer: null, error: null };
    if (url === "/agent/runs/supervisor-1/tool-executions") {
      return { run_id: "supervisor-1", executions: [], uncertain_count: 0 };
    }
    if (url.startsWith("/costs?execution_id=")) return [];
    throw new Error(`未预期的请求 ${url}`);
  });
}

function timelineRun(index: number) {
  return {
    ...summary,
    id: `timeline-run-${String(index).padStart(3, "0")}`,
    question: `历史运行 ${index}`,
    status: "completed",
    created_at: new Date(Date.UTC(2026, 11, 1, 0, 0, 0) - index * 60_000).toISOString(),
    updated_at: new Date(Date.UTC(2026, 11, 1, 0, 0, 0) - index * 60_000).toISOString(),
  };
}

const firstTimelinePage = Array.from({ length: 50 }, (_, index) => timelineRun(index + 1));
const secondTimelinePage = Array.from({ length: 50 }, (_, index) => timelineRun(index + 51));
const lastTimelinePage = Array.from({ length: 34 }, (_, index) => timelineRun(index + 101));

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  vi.useRealTimers();
  realtime.source = null;
  realtime.items = [];
  realtime.connection = "idle";
  realtime.error = "";
  realtime.reconnect.mockReset();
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
      if (url.startsWith("/costs?execution_id=")) return [];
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

  it("does not show the previous run's detail while the next run is loading", async () => {
    const second = {
      ...summary,
      id: "supervisor-2",
      question: "第二条运行",
      status: "completed",
      step_count: 2,
    };
    let resolveDetail: ((value: unknown) => void) | undefined;
    const secondDetail = new Promise((resolve) => {
      resolveDetail = resolve;
    });
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === "/agent/runs?limit=50") return [summary, second];
      if (url === "/agent/runs/supervisor-1") {
        return { ...summary, steps: [], answer: "旧运行的答案", error: null };
      }
      if (url === "/agent/runs/supervisor-2") return secondDetail;
      if (url === "/agent/runs/supervisor-1/tool-executions") {
        return { run_id: "supervisor-1", executions: [], uncertain_count: 0 };
      }
      if (url === "/agent/runs/supervisor-2/tool-executions") {
        return { run_id: "supervisor-2", executions: [], uncertain_count: 0 };
      }
      if (url.startsWith("/costs?execution_id=")) return [];
      throw new Error(`未预期的请求 ${url}`);
    });

    const { rerender } = render(<AgentTimelinePage runId="supervisor-1" />);
    expect(await screen.findByText("旧运行的答案")).toBeTruthy();
    expect(document.querySelector(".agent-timeline-actions .chip")?.textContent).toBe("部分完成");

    rerender(<AgentTimelinePage runId="supervisor-2" />);
    expect(screen.getByRole("heading", { name: "第二条运行" })).toBeTruthy();
    expect(screen.getByText("正在读取运行详情与事件…")).toBeTruthy();
    expect(screen.queryByText("旧运行的答案")).toBeNull();
    expect(document.querySelector(".agent-timeline-actions .chip")?.textContent).toBe("已完成");

    await act(async () => {
      resolveDetail?.({
        ...second,
        steps: [
          {
            step_index: 1,
            tool_name: "new_tool",
            status: "succeeded",
            arguments: {},
            result: null,
            error: null,
            created_at: "2026-12-15T01:32:00Z",
            completed_at: "2026-12-15T01:32:01Z",
          },
        ],
        answer: "新运行的答案",
        error: null,
      });
    });

    expect(await screen.findByText("新运行的答案")).toBeTruthy();
    expect(screen.queryByText("正在读取运行详情与事件…")).toBeNull();
    expect(screen.queryByText("旧运行的答案")).toBeNull();
  });

  it("keeps the current run detail visible while a manual refresh is in flight", async () => {
    let detailCalls = 0;
    let resolveDetail: ((value: unknown) => void) | undefined;
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === "/agent/runs?limit=50") return [summary];
      if (url === "/agent/runs/supervisor-1") {
        detailCalls += 1;
        if (detailCalls === 1) return { ...summary, steps: [], answer: "当前答案", error: null };
        return new Promise((resolve) => {
          resolveDetail = resolve;
        });
      }
      if (url === "/agent/runs/supervisor-1/tool-executions") {
        return { run_id: "supervisor-1", executions: [], uncertain_count: 0 };
      }
      if (url.startsWith("/costs?execution_id=")) return [];
      throw new Error(`未预期的请求 ${url}`);
    });

    render(<AgentTimelinePage runId="supervisor-1" />);
    expect(await screen.findByText("当前答案")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "刷新" }));

    expect(detailCalls).toBe(2);
    expect(screen.getByText("当前答案")).toBeTruthy();
    expect(screen.queryByText("正在读取运行详情与事件…")).toBeNull();

    await act(async () => {
      resolveDetail?.({ ...summary, steps: [], answer: "刷新后的答案", error: null });
    });
    expect(await screen.findByText("刷新后的答案")).toBeTruthy();
  });

  it("recovers missed timeline events from the control-task snapshot and can reconnect", async () => {
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === "/agent/runs?limit=50") return [summary];
      if (url === "/agent/runs/supervisor-1") {
        return { ...summary, steps: [], answer: null, error: null };
      }
      if (url === "/agent/runs/supervisor-1/tool-executions") {
        return { run_id: "supervisor-1", executions: [], uncertain_count: 0 };
      }
      if (url.startsWith("/costs?execution_id=")) return [];
      if (url === "/task-control/tasks/supervisor-1/events?after=3") {
        return {
          task_id: "supervisor-1",
          status: "completed",
          events: [
            {
              event_id: "evt-4",
              event_type: "step.completed",
              aggregate_version: 4,
              occurred_at: "2026-12-15T01:30:04Z",
              payload: { step_name: "核验页面" },
            },
            {
              event_id: "evt-5",
              event_type: "run.completed",
              aggregate_version: 5,
              occurred_at: "2026-12-15T01:30:05Z",
              payload: {},
            },
          ],
          next_after: 5,
          terminal: true,
          sse_url: "/api/runs/supervisor-1/events?after=5",
        };
      }
      if (url === "/task-control/tasks/supervisor-1/events?after=5") {
        return {
          task_id: "supervisor-1",
          status: "completed",
          events: [],
          next_after: null,
          terminal: true,
          sse_url: "/api/runs/supervisor-1/events?after=5",
        };
      }
      throw new Error(`未预期的请求 ${url}`);
    });

    render(<AgentTimelinePage runId="supervisor-1" />);
    await screen.findByText("执行事件");

    const source = realtime.source;
    expect(source).not.toBeNull();
    expect(source?.reconnect).not.toBe(false);
    expect(source?.recover).toBeTypeOf("function");

    const page = await source!.recover!(3, new AbortController().signal);
    expect(request).toHaveBeenCalledWith("/task-control/tasks/supervisor-1/events?after=3");
    expect(page.cursor).toBe(5);
    expect(page.terminal).toBe(true);
    expect(page.items.map((item) => item.event_id)).toEqual(["evt-4", "evt-5"]);
    expect(page.items.map((item) => item.aggregate_version)).toEqual([4, 5]);
    expect(page.items[0].event_type).toBe("step.completed");
    expect(request).toHaveBeenCalledWith("/task-control/tasks/supervisor-1/events?after=5");
  });

  it("walks every page of a terminal control-task snapshot before finishing recovery", async () => {
    let recoveryPageCalls = 0;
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
    const page = (events: unknown[], nextAfter: number | null) => {
      recoveryPageCalls += 1;
      return {
        task_id: "supervisor-1",
        status: "completed",
        events,
        next_after: nextAfter,
        terminal: true,
        sse_url: `/api/runs/supervisor-1/events?after=${nextAfter ?? ""}`,
      };
    };

    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === "/agent/runs?limit=50") return [summary];
      if (url === "/agent/runs/supervisor-1") {
        return { ...summary, steps: [], answer: null, error: null };
      }
      if (url === "/agent/runs/supervisor-1/tool-executions") {
        return { run_id: "supervisor-1", executions: [], uncertain_count: 0 };
      }
      if (url.startsWith("/costs?execution_id=")) return [];
      if (url === "/task-control/tasks/supervisor-1/events?after=3") {
        return page(firstPage, 203);
      }
      if (url === "/task-control/tasks/supervisor-1/events?after=203") {
        return page(lastPage, 205);
      }
      if (url === "/task-control/tasks/supervisor-1/events?after=205") {
        return page([], null);
      }
      throw new Error(`未预期的请求 ${url}`);
    });

    render(<AgentTimelinePage runId="supervisor-1" />);
    await screen.findByText("执行事件");
    const source = realtime.source;
    expect(source?.recover).toBeTypeOf("function");

    const recovered = await source!.recover!(3, new AbortController().signal);
    expect(recoveryPageCalls).toBe(3);
    expect(request).toHaveBeenCalledWith("/task-control/tasks/supervisor-1/events?after=3");
    expect(request).toHaveBeenCalledWith("/task-control/tasks/supervisor-1/events?after=203");
    expect(request).toHaveBeenCalledWith("/task-control/tasks/supervisor-1/events?after=205");
    expect(recovered.items).toHaveLength(202);
    expect(recovered.items[0].aggregate_version).toBe(4);
    expect(recovered.items[199].aggregate_version).toBe(203);
    expect(recovered.items[200].aggregate_version).toBe(204);
    expect(recovered.items[201].aggregate_version).toBe(205);
    expect(recovered.items[201].event_id).toBe("evt-205");
    expect(recovered.cursor).toBe(205);
    expect(recovered.terminal).toBe(true);
  });

  it("filters timeline events by text and scope, shows matched totals, and clears back to all", async () => {
    realtime.items = [
      {
        event_id: "evt-1",
        event_type: "execution.run.started",
        aggregate_version: 1,
        occurred_at: "2026-12-15T01:30:04Z",
        payload: { tool: "alpha" },
      },
      {
        event_id: "evt-2",
        event_type: "execution.step.failed",
        aggregate_version: 2,
        occurred_at: "2026-12-15T01:30:05Z",
        payload: { tool: "beta", error: "boom" },
      },
      {
        event_id: "evt-3",
        event_type: "execution.step.succeeded",
        aggregate_version: 3,
        occurred_at: "2026-12-15T01:30:06Z",
        payload: { tool: "beta" },
      },
    ];
    mockTimeline();
    render(<AgentTimelinePage runId="supervisor-1" />);
    await screen.findByText("执行事件");

    const eventPanel = () =>
      [...document.querySelectorAll(".panel")].find(
        (panel) => panel.querySelector("h2")?.textContent === "执行事件",
      )!;
    const rows = () => eventPanel().querySelectorAll(".trace-row");
    const count = () => eventPanel().querySelector(".panel-head .more")?.textContent;
    expect(rows()).toHaveLength(3);
    expect(count()).toBe("3 条");

    fireEvent.change(screen.getByRole("searchbox", { name: "搜索执行事件" }), {
      target: { value: "BETA" },
    });
    expect(rows()).toHaveLength(2);
    expect(count()).toBe("2 / 3 条");

    fireEvent.change(screen.getByRole("combobox", { name: "事件范围" }), {
      target: { value: "tools" },
    });
    expect(rows()).toHaveLength(2);
    expect(count()).toBe("2 / 3 条");

    fireEvent.change(screen.getByRole("combobox", { name: "事件范围" }), {
      target: { value: "errors" },
    });
    expect(rows()).toHaveLength(1);
    expect(rows()[0].textContent).toContain("步骤失败");
    expect(count()).toBe("1 / 3 条");

    fireEvent.change(screen.getByRole("searchbox", { name: "搜索执行事件" }), {
      target: { value: "does-not-exist" },
    });
    expect(rows()).toHaveLength(0);
    expect(screen.getByText("没有匹配的事件")).toBeTruthy();
    expect(count()).toBe("0 / 3 条");

    fireEvent.click(screen.getByRole("button", { name: "清除筛选" }));
    expect(rows()).toHaveLength(3);
    expect(count()).toBe("3 条");
    expect(screen.queryByRole("button", { name: "清除筛选" })).toBeNull();
  });

  it("resets event filters when another run is selected", async () => {
    realtime.items = [
      {
        event_id: "evt-1",
        event_type: "execution.step.failed",
        aggregate_version: 1,
        occurred_at: "2026-12-15T01:30:04Z",
        payload: { tool: "beta", error: "boom" },
      },
    ];
    const second = { ...summary, id: "supervisor-2", question: "第二条运行" };
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === "/agent/runs?limit=50") return [summary, second];
      if (url === "/agent/runs/supervisor-1") {
        return { ...summary, steps: [], answer: null, error: null };
      }
      if (url === "/agent/runs/supervisor-2") {
        return { ...second, steps: [], answer: null, error: null };
      }
      if (url.endsWith("/tool-executions")) {
        return { run_id: "supervisor", executions: [], uncertain_count: 0 };
      }
      if (url.startsWith("/costs?execution_id=")) return [];
      throw new Error(`未预期的请求 ${url}`);
    });

    const { rerender } = render(<AgentTimelinePage runId="supervisor-1" />);
    await screen.findByText("执行事件");
    fireEvent.change(screen.getByRole("searchbox", { name: "搜索执行事件" }), {
      target: { value: "beta" },
    });
    expect(document.querySelectorAll(".trace-row")).toHaveLength(1);

    rerender(<AgentTimelinePage runId="supervisor-2" />);
    await waitFor(() => expect(screen.getByRole("searchbox", { name: "搜索执行事件" })).toBeTruthy());
    expect((screen.getByRole("searchbox", { name: "搜索执行事件" }) as HTMLInputElement).value).toBe("");
    expect((screen.getByRole("combobox", { name: "事件范围" }) as HTMLSelectElement).value).toBe("all");
    expect(document.querySelectorAll(".trace-row")).toHaveLength(1);
    expect(screen.queryByRole("button", { name: "清除筛选" })).toBeNull();
  });

  it("replays events step by step, auto-plays at the selected speed, and exits cleanly", async () => {
    vi.useFakeTimers();
    realtime.items = [
      {
        event_id: "evt-1",
        event_type: "execution.run.started",
        aggregate_version: 1,
        occurred_at: "2026-12-15T01:30:04Z",
        payload: { tool: "alpha" },
      },
      {
        event_id: "evt-2",
        event_type: "execution.step.failed",
        aggregate_version: 2,
        occurred_at: "2026-12-15T01:30:05Z",
        payload: { tool: "beta", error: "boom" },
      },
      {
        event_id: "evt-3",
        event_type: "execution.step.succeeded",
        aggregate_version: 3,
        occurred_at: "2026-12-15T01:30:06Z",
        payload: { tool: "beta" },
      },
    ];
    mockTimeline();
    render(<AgentTimelinePage runId="supervisor-1" />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    const eventPanel = () =>
      [...document.querySelectorAll(".panel")].find(
        (panel) => panel.querySelector("h2")?.textContent === "执行事件",
      )!;
    const rows = () => eventPanel().querySelectorAll(".trace-row");
    const count = () => eventPanel().querySelector(".panel-head .more")?.textContent;
    expect(rows()).toHaveLength(3);
    expect(count()).toBe("3 条");

    fireEvent.click(screen.getByRole("button", { name: "回放事件" }));
    expect(rows()).toHaveLength(1);
    expect(count()).toBe("1 / 3 条");
    expect((screen.getByRole("button", { name: "上一步" }) as HTMLButtonElement).disabled).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: "下一步" }));
    expect(rows()).toHaveLength(2);
    expect(rows()[1].textContent).toContain("boom");
    expect(count()).toBe("2 / 3 条");

    fireEvent.click(screen.getByRole("button", { name: "4x" }));
    fireEvent.click(screen.getByRole("button", { name: "播放" }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(225);
    });
    expect(rows()).toHaveLength(3);
    expect(count()).toBe("3 / 3 条");
    expect(screen.getByRole("button", { name: "暂停" })).toBeTruthy();

    await act(async () => {
      await vi.advanceTimersByTimeAsync(225);
    });
    expect(screen.getByRole("button", { name: "播放" })).toBeTruthy();
    expect((screen.getByRole("button", { name: "下一步" }) as HTMLButtonElement).disabled).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: "上一步" }));
    expect(rows()).toHaveLength(2);
    expect(count()).toBe("2 / 3 条");

    fireEvent.click(screen.getByRole("button", { name: "退出回放" }));
    expect(rows()).toHaveLength(3);
    expect(count()).toBe("3 条");
    expect(screen.queryByRole("group", { name: "事件回放" })).toBeNull();
    expect(screen.getByRole("button", { name: "回放事件" })).toBeTruthy();
  });

  it("leaves replay mode when the filter changes and resets it after selecting another run", async () => {
    realtime.items = [
      {
        event_id: "evt-1",
        event_type: "execution.run.started",
        aggregate_version: 1,
        occurred_at: "2026-12-15T01:30:04Z",
        payload: { tool: "alpha" },
      },
      {
        event_id: "evt-2",
        event_type: "execution.step.failed",
        aggregate_version: 2,
        occurred_at: "2026-12-15T01:30:05Z",
        payload: { tool: "beta", error: "boom" },
      },
      {
        event_id: "evt-3",
        event_type: "execution.step.succeeded",
        aggregate_version: 3,
        occurred_at: "2026-12-15T01:30:06Z",
        payload: { tool: "beta" },
      },
    ];
    const second = { ...summary, id: "supervisor-2", question: "第二条运行" };
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === "/agent/runs?limit=50") return [summary, second];
      if (url === "/agent/runs/supervisor-1") {
        return { ...summary, steps: [], answer: null, error: null };
      }
      if (url === "/agent/runs/supervisor-2") {
        return { ...second, steps: [], answer: null, error: null };
      }
      if (url.endsWith("/tool-executions")) {
        return { run_id: "supervisor", executions: [], uncertain_count: 0 };
      }
      if (url.startsWith("/costs?execution_id=")) return [];
      throw new Error(`未预期的请求 ${url}`);
    });

    const { rerender } = render(<AgentTimelinePage runId="supervisor-1" />);
    await screen.findByText("执行事件");
    fireEvent.click(screen.getByRole("button", { name: "回放事件" }));
    fireEvent.click(screen.getByRole("button", { name: "下一步" }));
    expect(document.querySelectorAll(".trace-row")).toHaveLength(2);
    expect(screen.getByRole("group", { name: "事件回放" })).toBeTruthy();

    fireEvent.change(screen.getByRole("searchbox", { name: "搜索执行事件" }), {
      target: { value: "beta" },
    });
    expect(screen.queryByRole("group", { name: "事件回放" })).toBeNull();
    expect(screen.getByRole("button", { name: "回放事件" })).toBeTruthy();
    expect(document.querySelectorAll(".trace-row")).toHaveLength(2);

    fireEvent.click(screen.getByRole("button", { name: "清除筛选" }));
    fireEvent.click(screen.getByRole("button", { name: "回放事件" }));
    fireEvent.click(screen.getByRole("button", { name: "下一步" }));
    expect(document.querySelectorAll(".trace-row")).toHaveLength(2);

    rerender(<AgentTimelinePage runId="supervisor-2" />);
    await waitFor(() => expect(document.querySelector("h2")?.textContent).toBe("第二条运行"));
    expect(screen.queryByRole("group", { name: "事件回放" })).toBeNull();
    expect(screen.getByRole("button", { name: "回放事件" })).toBeTruthy();
    expect(document.querySelectorAll(".trace-row")).toHaveLength(3);
  });

  it("expands an event's raw payload and closes it when the event leaves the filtered list", async () => {
    realtime.items = [
      {
        event_id: "evt-1",
        event_type: "execution.run.started",
        aggregate_version: 1,
        occurred_at: "2026-12-15T01:30:04Z",
        payload: { tool: "alpha" },
      },
      {
        event_id: "evt-2",
        event_type: "execution.step.failed",
        aggregate_version: 2,
        occurred_at: "2026-12-15T01:30:05Z",
        payload: { tool: "beta", error: "boom", arguments: { path: "README.md" } },
      },
      {
        event_id: "evt-3",
        event_type: "execution.step.succeeded",
        aggregate_version: 3,
        occurred_at: "2026-12-15T01:30:06Z",
        payload: { tool: "beta" },
      },
    ];
    mockTimeline();
    render(<AgentTimelinePage runId="supervisor-1" />);
    await screen.findByText("执行事件");

    expect(screen.queryByRole("region", { name: "事件 #2 原始载荷" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "查看 #2 事件详情" }));
    const detail = screen.getByRole("region", { name: "事件 #2 原始载荷" });
    expect(detail.textContent).toContain("evt-2");
    expect(detail.textContent).toContain("execution.step.failed");
    expect(detail.textContent).toContain('"error": "boom"');
    expect(detail.textContent).toContain('"path": "README.md"');
    expect(
      screen.getByRole("button", { name: "收起 #2 事件详情" }).getAttribute("aria-expanded"),
    ).toBe("true");
    expect(document.querySelectorAll(".trace-row")).toHaveLength(3);

    fireEvent.click(screen.getByRole("button", { name: "查看 #1 事件详情" }));
    expect(screen.queryByRole("region", { name: "事件 #2 原始载荷" })).toBeNull();
    expect(screen.getByRole("region", { name: "事件 #1 原始载荷" })).toBeTruthy();

    fireEvent.change(screen.getByRole("searchbox", { name: "搜索执行事件" }), {
      target: { value: "beta" },
    });
    await waitFor(() =>
      expect(screen.queryByRole("region", { name: "事件 #1 原始载荷" })).toBeNull(),
    );
    fireEvent.click(screen.getByRole("button", { name: "清除筛选" }));
    expect(screen.queryByRole("region", { name: "事件 #1 原始载荷" })).toBeNull();
    expect(screen.getByRole("button", { name: "查看 #1 事件详情" })).toBeTruthy();
  });

  it("reports a failed event stream instead of claiming a live refresh and offers reconnect", async () => {
    mockTimeline();
    realtime.connection = "failed";
    realtime.error = "事件流 HTTP 403";

    render(<AgentTimelinePage runId="supervisor-1" />);
    await screen.findByText("执行事件");

    expect(document.querySelector(".agent-current-state")?.textContent).toBe("事件流连接失败");
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("事件流连接失败");
    expect(alert.textContent).toContain("事件流 HTTP 403");

    fireEvent.click(screen.getByRole("button", { name: "重新连接" }));
    expect(realtime.reconnect).toHaveBeenCalledTimes(1);
  });

  it("shows reconnecting while an active run is recovering its event stream", async () => {
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === "/agent/runs?limit=50") return [{ ...summary, status: "running" }];
      if (url === "/agent/runs/supervisor-1") {
        return { ...summary, status: "running", steps: [], answer: null, error: null };
      }
      if (url === "/agent/runs/supervisor-1/tool-executions") {
        return { run_id: "supervisor-1", executions: [], uncertain_count: 0 };
      }
      if (url.startsWith("/costs?execution_id=")) return [];
      throw new Error(`未预期的请求 ${url}`);
    });
    realtime.connection = "reconnecting";
    realtime.error = "Failed to fetch";

    render(<AgentTimelinePage runId="supervisor-1" />);
    await screen.findByText("执行事件");

    expect(document.querySelector(".agent-current-state")?.textContent).toBe("正在重连事件流");
    expect(screen.queryByRole("button", { name: "重新连接" })).toBeNull();
  });

  it("uses the real detail definition snapshot when the list summary has no run metadata", async () => {
    const detail = {
      id: "supervisor-1",
      question: summary.question,
      status: "partial",
      created_at: summary.created_at,
      updated_at: summary.updated_at,
      agent_id: "agent-detail-1234",
      knowledge_base_id: "kb-detail-5678",
      definition_snapshot: JSON.stringify({
        name: "Knowledge Assistant",
        run_model: "deepseek-flash",
      }),
      steps: [],
      answer: null,
      error: null,
    };
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === "/agent/runs?limit=50") {
        return [
          {
            ...summary,
            agent_id: null,
            agent_name: null,
            knowledge_base_id: "",
            knowledge_base_name: null,
            model: null,
            model_profile_name: null,
          },
        ];
      }
      if (url === "/agent/runs/supervisor-1") return detail;
      if (url === "/agent/runs/supervisor-1/tool-executions") {
        return { run_id: "supervisor-1", executions: [], uncertain_count: 0 };
      }
      if (url.startsWith("/costs?execution_id=")) return [];
      throw new Error(`未预期的请求 ${url}`);
    });

    render(<AgentTimelinePage runId="supervisor-1" />);
    await waitFor(() =>
      expect(document.querySelector(".agent-timeline-title p")?.textContent).toContain(
        "Knowledge Assistant",
      ),
    );
    const meta = document.querySelector(".agent-timeline-title p")?.textContent ?? "";
    expect(meta).toContain("deepseek-flash");
    expect(meta).toContain("kb-detail-5678");
    expect(document.body.textContent).not.toContain("自动路由");
    expect(document.body.textContent).not.toContain("平台默认模型");
    expect(document.body.textContent).not.toContain("全部知识库");
  });

  it("labels missing run metadata as unavailable instead of guessing defaults", async () => {
    const noMeta = {
      ...summary,
      agent_id: null,
      agent_name: null,
      knowledge_base_id: "",
      knowledge_base_name: null,
      model: null,
      model_profile_name: null,
    };
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === "/agent/runs?limit=50") return [noMeta];
      if (url === "/agent/runs/supervisor-1") {
        return {
          id: "supervisor-1",
          question: summary.question,
          status: "partial",
          created_at: summary.created_at,
          updated_at: summary.updated_at,
          steps: [],
          answer: null,
          error: null,
        };
      }
      if (url === "/agent/runs/supervisor-1/tool-executions") {
        return { run_id: "supervisor-1", executions: [], uncertain_count: 0 };
      }
      if (url.startsWith("/costs?execution_id=")) return [];
      throw new Error(`未预期的请求 ${url}`);
    });

    render(<AgentTimelinePage runId="supervisor-1" />);
    await waitFor(() =>
      expect(document.querySelector(".agent-timeline-title p")?.textContent).toContain("未提供"),
    );
    const meta = document.querySelector(".agent-timeline-title p")?.textContent ?? "";
    expect(meta).toContain("未提供 · 未提供 · 未提供");
    expect(document.querySelector(".agent-run-sub")?.textContent).toContain("未提供");
    expect(document.body.textContent).not.toContain("自动路由");
    expect(document.body.textContent).not.toContain("平台默认模型");
    expect(document.body.textContent).not.toContain("全部知识库");
  });

  it("按 execution_id 汇总成本，不被旧 agent_run_id 字段误导", async () => {
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === "/agent/runs?limit=50") return [summary];
      if (url === "/agent/runs/supervisor-1") {
        return { ...summary, steps: [], answer: null, error: null };
      }
      if (url === "/agent/runs/supervisor-1/tool-executions") {
        return { run_id: "supervisor-1", executions: [], uncertain_count: 0 };
      }
      if (url === "/costs?execution_id=supervisor-1&limit=500") {
        return [
          { execution_id: "supervisor-1", agent_run_id: null, amount: 0.0123, currency: "USD" },
          { execution_id: "other-run", agent_run_id: "supervisor-1", amount: 5, currency: "USD" },
        ];
      }
      throw new Error(`未预期的请求 ${url}`);
    });

    render(<AgentTimelinePage runId="supervisor-1" />);

    expect(await screen.findByText("$0.01")).toBeTruthy();
    expect(screen.queryByText("$5.00")).toBeNull();
  });

  it("reads the selected run's cost by execution_id when it is outside the latest tenant ledger page", async () => {
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === "/agent/runs?limit=50") return [summary];
      if (url === "/agent/runs/supervisor-1") {
        return { ...summary, steps: [], answer: null, error: null };
      }
      if (url === "/agent/runs/supervisor-1/tool-executions") {
        return { run_id: "supervisor-1", executions: [], uncertain_count: 0 };
      }
      if (url === "/costs?limit=200") {
        return [{ execution_id: "other-run", agent_run_id: null, amount: 5, currency: "USD" }];
      }
      if (url === "/costs?execution_id=supervisor-1&limit=500") {
        return [{ execution_id: "supervisor-1", agent_run_id: null, amount: 0.0123, currency: "USD" }];
      }
      throw new Error(`未预期的请求 ${url}`);
    });

    render(<AgentTimelinePage runId="supervisor-1" />);

    expect(await screen.findByText("$0.01")).toBeTruthy();
    const costRequests = request.mock.calls
      .map(([path]) => String(path))
      .filter((url) => url.startsWith("/costs?"));
    expect(costRequests).toContain("/costs?execution_id=supervisor-1&limit=500");
    expect(costRequests).not.toContain("/costs?limit=200");
  });

  it("按服务器 offset 加载更早的运行，并在最后一页停止", async () => {
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === "/agent/runs?limit=50") return firstTimelinePage;
      if (url === "/agent/runs?limit=50&offset=50") return secondTimelinePage;
      if (url === "/agent/runs?limit=50&offset=100") return lastTimelinePage;
      throw new Error(`未预期的请求 ${url}`);
    });

    render(<AgentTimelinePage runId={null} />);
    expect(await screen.findByText("历史运行 1")).toBeTruthy();

    fireEvent.click(await screen.findByRole("button", { name: "加载更多运行" }));
    expect(await screen.findByText("历史运行 51")).toBeTruthy();
    await waitFor(() =>
      expect(screen.getByRole("button", { name: "加载更多运行" })).toBeTruthy(),
    );

    fireEvent.click(screen.getByRole("button", { name: "加载更多运行" }));
    expect(await screen.findByText("历史运行 134")).toBeTruthy();
    await waitFor(() => expect(screen.queryByRole("button", { name: "加载更多运行" })).toBeNull());
    expect(document.querySelector(".agent-run-list-head span:last-child")?.textContent).toBe("134");
    expect(
      request.mock.calls.filter(([path]) => String(path).startsWith("/agent/runs?limit=50&offset=")),
    ).not.toHaveLength(0);
  });

  it("加载更多失败时保留已加载运行，并可重试成功", async () => {
    let offsetCalls = 0;
    const shortenedSecondPage = secondTimelinePage.slice(0, 30);
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === "/agent/runs?limit=50") return firstTimelinePage;
      if (url === "/agent/runs?limit=50&offset=50") {
        offsetCalls += 1;
        if (offsetCalls === 1) throw new Error("第二页读取失败");
        return shortenedSecondPage;
      }
      if (url === "/agent/runs?limit=50&offset=100") return [];
      throw new Error(`未预期的请求 ${url}`);
    });

    render(<AgentTimelinePage runId={null} />);
    expect(await screen.findByText("历史运行 1")).toBeTruthy();

    fireEvent.click(await screen.findByRole("button", { name: "加载更多运行" }));
    expect(await screen.findByText("加载更多运行失败：第二页读取失败")).toBeTruthy();
    expect(screen.getByText("历史运行 1")).toBeTruthy();
    expect(screen.queryByText("历史运行 51")).toBeNull();
    expect(screen.getByRole("button", { name: "加载更多运行" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "加载更多运行" }));
    expect(await screen.findByText("历史运行 80")).toBeTruthy();
    await waitFor(() => expect(screen.queryByText(/加载更多运行失败/)).toBeNull());
    expect(document.querySelector(".agent-run-list-head span:last-child")?.textContent).toBe("80");
    expect(offsetCalls).toBe(2);
  });

  it("加载更早运行后刷新页面仍保留已加载的整个窗口", async () => {
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === "/agent/runs?limit=50") return firstTimelinePage;
      if (url === "/agent/runs?limit=50&offset=50") return secondTimelinePage;
      if (url === "/agent/runs?limit=50&offset=100") return lastTimelinePage;
      throw new Error(`未预期的请求 ${url}`);
    });
    const offset100Calls = () =>
      request.mock.calls.filter(([path]) => path === "/agent/runs?limit=50&offset=100").length;

    render(<AgentTimelinePage runId={null} />);
    expect(await screen.findByText("历史运行 1")).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: "加载更多运行" }));
    expect(await screen.findByText("历史运行 51")).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: "加载更多运行" }));
    expect(await screen.findByText("历史运行 134")).toBeTruthy();
    await waitFor(() => expect(screen.queryByRole("button", { name: "加载更多运行" })).toBeNull());
    const beforeRefresh = offset100Calls();

    fireEvent.click(screen.getByRole("button", { name: "刷新" }));
    await waitFor(() => expect(offset100Calls()).toBeGreaterThan(beforeRefresh));
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 0));
    });
    expect(screen.getByText("历史运行 134")).toBeTruthy();
    expect(document.querySelector(".agent-run-list-head span:last-child")?.textContent).toBe("134");
    expect(screen.queryByRole("button", { name: "加载更多运行" })).toBeNull();
  });
});
