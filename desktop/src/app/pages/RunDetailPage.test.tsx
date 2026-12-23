// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { fmtTime } from "../../ui";

const request = vi.fn();
const navigate = vi.fn();
interface CapturedSource {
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
const getControlTask = vi.hoisted(() =>
  vi.fn(() => Promise.reject(new Error("control task unavailable"))),
);

vi.mock("../api", () => ({
  client: { request: (...args: unknown[]) => request(...args) },
  getControlTask: (taskId: string) => getControlTask(taskId),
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
      items: realtime.items,
      connection: realtime.connection,
      error: realtime.error,
      cursor: 0,
      terminal: false,
      reconnect: realtime.reconnect,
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
    if (url === "/runs/run-1/events?format=json&after=0&limit=500") return { events: [] };
    if (url === "/costs?execution_id=run-1&limit=500") return [];
    throw new Error(`未预期的请求 ${url}`);
  });
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  vi.useRealTimers();
  realtime.source = null;
  realtime.items = [];
  realtime.connection = "idle";
  realtime.error = "";
  realtime.reconnect.mockReset();
  getControlTask.mockReset();
  getControlTask.mockRejectedValue(new Error("control task unavailable"));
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
      if (url === "/runs/run-1/events?format=json&after=0&limit=500") return { events: [] };
      if (url === "/costs?execution_id=run-1&limit=500") return [];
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

  it("replays loaded events step by step, auto-plays at the selected speed, and exits cleanly", async () => {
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
    mockRunDetail();
    render(<RunDetailPage runId="run-1" />);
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
    expect(count()).toBe("3 条 · #3");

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
    expect(count()).toBe("3 条 · #3");
    expect(screen.queryByRole("group", { name: "事件回放" })).toBeNull();
    expect(screen.getByRole("button", { name: "回放事件" })).toBeTruthy();
  });

  it("resets replay state after selecting another run", async () => {
    vi.useFakeTimers();
    realtime.items = [
      {
        event_id: "evt-1",
        event_type: "execution.run.started",
        aggregate_version: 1,
        occurred_at: "2026-12-15T01:30:04Z",
        payload: {},
      },
      {
        event_id: "evt-2",
        event_type: "execution.step.succeeded",
        aggregate_version: 2,
        occurred_at: "2026-12-15T01:30:05Z",
        payload: {},
      },
      {
        event_id: "evt-3",
        event_type: "execution.run.succeeded",
        aggregate_version: 3,
        occurred_at: "2026-12-15T01:30:06Z",
        payload: {},
      },
    ];
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === "/agent/runs/run-1") return detail;
      if (url === "/agent/runs/run-2") return { ...detail, id: "run-2", question: "第二条运行" };
      if (url.includes("/events?format=json&after=0&limit=500")) return { events: [] };
      if (url.startsWith("/costs?execution_id=")) return [];
      if (url.startsWith("/runs/")) return url.endsWith("/deliveries") ? [] : { run_id: "run-1", status: "none", files: [] };
      throw new Error(`未预期的请求 ${url}`);
    });

    const { rerender } = render(<RunDetailPage runId="run-1" />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    fireEvent.click(screen.getByRole("button", { name: "回放事件" }));
    fireEvent.click(screen.getByRole("button", { name: "下一步" }));
    expect(document.querySelectorAll(".trace-row")).toHaveLength(2);
    expect(screen.getByRole("group", { name: "事件回放" })).toBeTruthy();

    rerender(<RunDetailPage runId="run-2" />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(screen.getByRole("heading", { level: 1, name: "第二条运行" })).toBeTruthy();
    expect(screen.queryByRole("group", { name: "事件回放" })).toBeNull();
    expect(screen.getByRole("button", { name: "回放事件" })).toBeTruthy();
    expect(document.querySelectorAll(".trace-row")).toHaveLength(3);
  });

  it("does not show the previous run's control actions while the next control snapshot is loading", async () => {
    const oldControl = {
      id: "run-1",
      kind: "agent",
      status: "waiting_approval",
      created_at: "2026-12-15T01:30:00Z",
      next_sequence: 1,
      actions: {
        pause: { supported: false, reason: "当前 Harness 不支持运行中暂停，请取消或等待完成" },
        resume: { supported: true, states: ["waiting_approval"] },
        cancel: { supported: true, states: ["waiting_approval"] },
      },
    };
    let resolveSecondControl: ((value: unknown) => void) | null = null;
    const secondControl = new Promise((resolve) => {
      resolveSecondControl = resolve;
    });
    getControlTask.mockImplementation((taskId: unknown) => {
      if (taskId === "run-1") return Promise.resolve(oldControl);
      if (taskId === "run-2") return secondControl;
      return Promise.reject(new Error("unknown run"));
    });
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === "/agent/runs/run-1") return { ...detail, status: "failed" };
      if (url === "/agent/runs/run-2") return { ...detail, id: "run-2", question: "第二条运行" };
      if (url.includes("/events?format=json&after=0&limit=500")) return { events: [] };
      if (url.startsWith("/costs?execution_id=")) return [];
      if (url.startsWith("/runs/")) {
        return url.endsWith("/deliveries") ? [] : { run_id: "run-1", status: "none", files: [] };
      }
      throw new Error(`未预期的请求 ${url}`);
    });

    const { rerender } = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });
    await waitFor(() => expect(screen.getByRole("button", { name: "恢复运行" })).toBeTruthy());
    expect(screen.getByRole("button", { name: "取消任务" })).toBeTruthy();

    rerender(<RunDetailPage runId="run-2" />);
    await screen.findByRole("heading", { level: 1, name: "第二条运行" });
    expect(screen.queryByRole("button", { name: "恢复运行" })).toBeNull();
    expect(screen.queryByRole("button", { name: "取消任务" })).toBeNull();
    expect(screen.queryByText("当前 Harness 不支持运行中暂停，请取消或等待完成")).toBeNull();

    await act(async () => {
      resolveSecondControl?.({ ...oldControl, id: "run-2", status: "succeeded" });
      await Promise.resolve();
    });
    expect(screen.queryByRole("button", { name: "恢复运行" })).toBeNull();
    expect(screen.getByRole("heading", { level: 1, name: "第二条运行" })).toBeTruthy();
  });

  it("expands one event's raw payload without changing the event list", async () => {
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
    mockRunDetail();
    render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });

    const eventPanel = () =>
      [...document.querySelectorAll(".panel")].find(
        (panel) => panel.querySelector("h2")?.textContent === "执行事件",
      )!;
    expect(eventPanel().querySelectorAll(".trace-row")).toHaveLength(3);
    expect(screen.queryByRole("region", { name: "事件 #2 原始载荷" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "查看 #2 事件详情" }));
    const detail = screen.getByRole("region", { name: "事件 #2 原始载荷" });
    expect(detail.textContent).toContain("evt-2");
    expect(detail.textContent).toContain('"error": "boom"');
    expect(eventPanel().querySelectorAll(".trace-row")).toHaveLength(3);
    expect(eventPanel().querySelector(".panel-head .more")?.textContent).toBe("3 条 · #3");

    fireEvent.click(screen.getByRole("button", { name: "收起 #2 事件详情" }));
    expect(screen.queryByRole("region", { name: "事件 #2 原始载荷" })).toBeNull();
  });
});

describe("RunDetailPage basic information", () => {
  function infoValue(container: HTMLElement, label: string): string | null {
    const section = [...container.querySelectorAll("section.panel")].find(
      (panel) => panel.querySelector("h2")?.textContent === "基本信息",
    );
    const dt = [...(section?.querySelectorAll("dt") ?? [])].find(
      (item) => item.textContent?.trim() === label,
    );
    return dt?.nextElementSibling?.textContent?.replace(/\s+/g, " ").trim() ?? null;
  }

  function infoTitle(container: HTMLElement, label: string): string | null {
    const section = [...container.querySelectorAll("section.panel")].find(
      (panel) => panel.querySelector("h2")?.textContent === "基本信息",
    );
    const dt = [...(section?.querySelectorAll("dt") ?? [])].find(
      (item) => item.textContent?.trim() === label,
    );
    return dt?.nextElementSibling?.querySelector("[title]")?.getAttribute("title") ?? null;
  }

  function lineageValue(container: HTMLElement, label: string): string | null {
    const section = [...container.querySelectorAll("section.panel")].find(
      (panel) => panel.querySelector("h2")?.textContent === "运行血缘",
    );
    const dt = [...(section?.querySelectorAll("dt") ?? [])].find(
      (item) => item.textContent?.trim() === label,
    );
    return dt?.nextElementSibling?.textContent?.replace(/\s+/g, " ").trim() ?? null;
  }

  function lineageTitle(container: HTMLElement, label: string): string | null {
    const section = [...container.querySelectorAll("section.panel")].find(
      (panel) => panel.querySelector("h2")?.textContent === "运行血缘",
    );
    const dt = [...(section?.querySelectorAll("dt") ?? [])].find(
      (item) => item.textContent?.trim() === label,
    );
    return dt?.nextElementSibling?.querySelector("[title]")?.getAttribute("title") ?? null;
  }

  function mockDetail(
    overrides: Record<string, unknown>,
    metricResponses: { events?: Record<string, unknown>[]; costs?: Record<string, unknown>[]; reject?: boolean } = {},
  ) {
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === "/agent/runs/run-1") return { ...detail, ...overrides };
      if (url === "/runs/run-1/changes") return { run_id: "run-1", status: "none", files: [] };
      if (url === "/runs/run-1/deliveries") return [];
      if (url === "/runs/run-1/events?format=json&after=0&limit=500") {
        if (metricResponses.reject) throw new Error("events failed");
        return { events: metricResponses.events ?? [] };
      }
      if (url === "/costs?execution_id=run-1&limit=500") {
        if (metricResponses.reject) throw new Error("costs failed");
        return metricResponses.costs ?? [];
      }
      throw new Error(`未预期的请求 ${url}`);
    });
  }

  it("shows the persisted agent, model, knowledge base and timestamps instead of placeholders", async () => {
    mockDetail({
      agent_id: "agent-real-12345678",
      knowledge_base_id: "kb-real-12345678",
      definition_snapshot: JSON.stringify({
        name: "Code Explorer",
        run_model: "deepseek-flash",
      }),
    });
    const { container } = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });

    await waitFor(() => expect(infoValue(container, "Agent")).toBe("Code Explorer"));
    expect(infoValue(container, "模型")).toBe("deepseek-flash");
    expect(infoValue(container, "知识库")).toBe("kb-real-12345678");
    expect(infoValue(container, "开始")).not.toBe("—");
    expect(infoValue(container, "更新")).not.toBe("—");
    expect(container.textContent).not.toContain("自动路由");
    expect(container.textContent).not.toContain("平台默认模型");

    const subtitle = container.querySelector(".detail-head p")?.textContent ?? "";
    expect(subtitle).toContain("Code Explorer");
    expect(subtitle).toContain("kb-real-");
  });

  it("keeps explicit model fields ahead of the snapshot and does not invent missing details", async () => {
    mockDetail({
      model: "flash-direct",
      model_profile_name: "profile-ignored",
      definition_snapshot: JSON.stringify({ name: "Code Explorer", run_model: "snapshot-model" }),
    });
    const explicit = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });
    await waitFor(() => expect(infoValue(explicit.container, "模型")).toBe("flash-direct"));
    explicit.unmount();

    mockDetail({
      model: null,
      model_profile_name: "profile-pinned",
      definition_snapshot: JSON.stringify({ name: "Code Explorer", run_model: "snapshot-model" }),
    });
    const profile = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });
    await waitFor(() => expect(infoValue(profile.container, "模型")).toBe("profile-pinned"));
    profile.unmount();

    mockDetail({ definition_snapshot: "{not-json" });
    const malformed = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });
    expect(infoValue(malformed.container, "Agent")).toBe("未提供");
    expect(infoValue(malformed.container, "模型")).toBe("未提供");
    expect(infoValue(malformed.container, "知识库")).toBe("未提供");
  });

  it("keeps loaded events visible when the event stream fails and offers a reconnect", async () => {
    mockRunDetail();
    realtime.items = [
      {
        event_id: "evt-1",
        event_type: "execution.step.succeeded",
        aggregate_version: 1,
        occurred_at: "2026-12-15T01:30:04Z",
        payload: {},
      },
    ];
    realtime.connection = "failed";
    realtime.error = "事件流 HTTP 403";

    render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("事件流连接失败");
    expect(alert.textContent).toContain("事件流 HTTP 403");
    expect(document.querySelectorAll(".trace-row")).toHaveLength(1);

    fireEvent.click(screen.getByRole("button", { name: "重新连接" }));
    expect(realtime.reconnect).toHaveBeenCalledTimes(1);
  });

  it("does not report a reconnecting stream as a failure while automatic recovery is running", async () => {
    mockRunDetail();
    realtime.connection = "reconnecting";
    realtime.error = "Failed to fetch";

    render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });

    expect(document.querySelector(".detail-head")?.textContent).toContain("重连中");
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("button", { name: "重新连接" })).toBeNull();
  });

  it("shows elapsed time plus token usage and cost totals from the read-only metric sources", async () => {
    mockDetail(
      { created_at: "2026-12-15T01:30:00Z", updated_at: "2026-12-15T01:30:09.500Z" },
      {
        events: [
          { event_type: "execution.run.started", payload: {} },
          {
            event_type: "execution.usage.reported",
            payload: { prompt_tokens: 1200, completion_tokens: 300 },
          },
          {
            event_type: "execution.usage.reported",
            payload: { prompt_tokens: 800, completion_tokens: 0 },
          },
        ],
        costs: [
          { execution_id: "run-1", agent_run_id: null, amount: 0.0123, currency: "USD" },
          { execution_id: "run-other", agent_run_id: "run-1", amount: 5, currency: "USD" },
          { execution_id: "run-1", agent_run_id: "reviewer-exec", amount: 0.0012, currency: "USD" },
        ],
      },
    );
    const { container } = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });

    await waitFor(() => expect(infoValue(container, "Token")).toBe("2,300"));
    expect(infoValue(container, "成本")).toBe("$0.0135");
    expect(infoValue(container, "耗时")).toBe("9.5s");
    expect(request).toHaveBeenCalledWith(
      "/runs/run-1/events?format=json&after=0&limit=500",
      expect.objectContaining({ signal: expect.anything() }),
    );
    expect(request).toHaveBeenCalledWith(
      "/costs?execution_id=run-1&limit=500",
      expect.objectContaining({ signal: expect.anything() }),
    );
  });

  it("keeps missing token and cost data unavailable instead of reporting zero", async () => {
    mockDetail({});
    const { container } = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });

    await waitFor(() => expect(infoValue(container, "Token")).toBe("未提供"));
    expect(infoValue(container, "成本")).toBe("未提供");
    expect(infoValue(container, "耗时")).toBe("1m00s");
    expect(screen.queryByRole("status")).toBeNull();
  });

  it("adds tokens from usage events that arrive on the live event stream", async () => {
    mockDetail({});
    const { container, rerender } = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });
    await waitFor(() => expect(infoValue(container, "Token")).toBe("未提供"));

    realtime.items = [
      {
        event_id: "evt-usage",
        event_type: "execution.usage.reported",
        aggregate_version: 1,
        occurred_at: "2026-12-15T01:30:04Z",
        payload: { prompt_tokens: 1000, completion_tokens: 250 },
      },
    ];
    rerender(<RunDetailPage runId="run-1" />);
    expect(infoValue(container, "Token")).toBe("1,250");
  });

  it("keeps the run readable and explains when an auxiliary metric source fails", async () => {
    mockDetail({}, { reject: true });
    const { container } = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });

    await waitFor(() => expect(infoValue(container, "Token")).toBe("未提供"));
    expect(screen.getByRole("status").textContent).toContain("部分指标不可用：Token、成本");
    expect(infoValue(container, "成本")).toBe("未提供");
    expect(document.querySelectorAll(".trace-row")).toHaveLength(0);
  });

  it("shows the persisted tool allowlist and its source on the full run details", async () => {
    mockDetail({ allowed_tools: JSON.stringify(["knowledge_search", " local_list_dir "]) });
    const { container } = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });

    await waitFor(() =>
      expect(infoValue(container, "工具白名单")).toBe("knowledge_search、local_list_dir"),
    );
    expect(infoTitle(container, "工具白名单")).toBe("运行详情中的 allowed_tools");
    expect(
      [...container.querySelectorAll(".kv dd")].some(
        (dd) =>
          dd.textContent === "knowledge_search、local_list_dir" && dd.querySelector("code") !== null,
      ),
    ).toBe(true);
  });

  it("keeps the empty allowlist distinct from missing or malformed policy data", async () => {
    mockDetail({ allowed_tools: "[]" });
    const empty = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });

    await waitFor(() => expect(infoValue(empty.container, "工具白名单")).toBe("未限制（空名单）"));
    expect(infoTitle(empty.container, "工具白名单")).toBe(
      "运行详情 allowed_tools 为空：不按工具名称设置白名单；仍受风险上限与沙箱约束",
    );
    empty.unmount();

    mockDetail({});
    const missing = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });
    await waitFor(() => expect(infoValue(missing.container, "工具白名单")).toBe("未提供"));
    expect(infoTitle(missing.container, "工具白名单")).toBe("运行详情未提供 allowed_tools");
    missing.unmount();

    mockDetail({ allowed_tools: "{not-json" });
    const malformed = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });
    await waitFor(() => expect(infoValue(malformed.container, "工具白名单")).toBe("未提供"));
    expect(infoTitle(malformed.container, "工具白名单")).toBe("运行详情 allowed_tools 无法解析");
  });

  it("shows the persisted agent version, project and task references from the run detail", async () => {
    mockDetail({
      agent_version_id: "a01e47f1-8d96-40cb-8e69-7b2d39c79666",
      project_id: "2db2ca1c-7c6e-46c1-a218-524ccbceb359",
      task_id: "26861f4e-2d4f-4dd1-b1c1-8f12d3ebbd24",
    });
    const { container } = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });

    await waitFor(() =>
      expect(infoValue(container, "Agent 版本")).toBe("a01e47f1-8d96-40cb-8e69-7b2d39c79666"),
    );
    expect(infoTitle(container, "Agent 版本")).toBe("运行详情中的 agent_version_id");
    expect(infoValue(container, "项目")).toBe("2db2ca1c-7c6e-46c1-a218-524ccbceb359");
    expect(infoTitle(container, "项目")).toBe("运行详情中的 project_id");
    expect(infoValue(container, "任务")).toBe("26861f4e-2d4f-4dd1-b1c1-8f12d3ebbd24");
    expect(infoTitle(container, "任务")).toBe("运行详情中的 task_id");
  });

  it("keeps missing or blank run references unavailable instead of inventing ids", async () => {
    mockDetail({
      agent_version_id: null,
      project_id: "   ",
      task_id: undefined,
    });
    const { container } = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });

    await waitFor(() => expect(infoValue(container, "Agent 版本")).toBe("未提供"));
    expect(infoTitle(container, "Agent 版本")).toBe("运行详情未提供 agent_version_id");
    expect(infoValue(container, "项目")).toBe("未提供");
    expect(infoTitle(container, "项目")).toBe("运行详情未提供 project_id");
    expect(infoValue(container, "任务")).toBe("未提供");
    expect(infoTitle(container, "任务")).toBe("运行详情未提供 task_id");
  });

  it("shows the effective risk ceiling, sandbox profile and lifecycle counters", async () => {
    mockDetail({
      max_risk_level: "CRITICAL",
      sandbox_profile: "restricted",
      permission_mode: "default",
      approval_count: 2,
      resume_count: 1,
    });
    const { container } = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });

    await waitFor(() =>
      expect(infoValue(container, "风险天花板")).toBe("MEDIUM由restricted 沙箱收紧（记录 CRITICAL）"),
    );
    expect(infoTitle(container, "风险天花板")).toBe(
      "生效上限=MEDIUM；运行记录 max_risk_level=CRITICAL；由restricted 沙箱进一步收紧",
    );
    expect(infoValue(container, "沙箱档位")).toBe("restricted");
    expect(infoTitle(container, "沙箱档位")).toBe("运行详情中的 sandbox_profile");
    expect(infoValue(container, "审批次数")).toBe("2");
    expect(infoTitle(container, "审批次数")).toBe("运行详情中的 approval_count");
    expect(infoValue(container, "续跑次数")).toBe("1");
    expect(infoTitle(container, "续跑次数")).toBe("运行详情中的 resume_count");
  });

  it("tightens a read-only risk ceiling to LOW and still shows zero counters", async () => {
    mockDetail({
      max_risk_level: "CRITICAL",
      sandbox_profile: "standard",
      permission_mode: "read_only",
      approval_count: 0,
      resume_count: 0,
    });
    const { container } = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });

    await waitFor(() => expect(infoValue(container, "风险天花板")).toBe("LOW由只读模式收紧（记录 CRITICAL）"));
    expect(infoTitle(container, "风险天花板")).toBe(
      "生效上限=LOW；运行记录 max_risk_level=CRITICAL；由只读模式进一步收紧",
    );
    expect(infoValue(container, "沙箱档位")).toBe("standard");
    expect(infoTitle(container, "沙箱档位")).toBe("运行详情中的 sandbox_profile");
    expect(infoValue(container, "审批次数")).toBe("0");
    expect(infoValue(container, "续跑次数")).toBe("0");
  });

  it("keeps missing policy fields and counters unavailable instead of inventing zeros", async () => {
    mockDetail({
      max_risk_level: undefined,
      sandbox_profile: "   ",
      approval_count: undefined,
      resume_count: null,
    });
    const { container } = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });

    await waitFor(() => expect(infoValue(container, "风险天花板")).toBe("未提供"));
    expect(infoTitle(container, "风险天花板")).toBe("运行详情未提供 max_risk_level");
    expect(infoValue(container, "沙箱档位")).toBe("未提供");
    expect(infoTitle(container, "沙箱档位")).toBe("运行详情未提供 sandbox_profile");
    expect(infoValue(container, "审批次数")).toBe("未提供");
    expect(infoTitle(container, "审批次数")).toBe("运行详情未提供 approval_count");
    expect(infoValue(container, "续跑次数")).toBe("未提供");
    expect(infoTitle(container, "续跑次数")).toBe("运行详情未提供 resume_count");
  });

  it("shows the persisted worktree, device and files scope from the run detail", async () => {
    mockDetail({
      worktree_id: "e194aa2a-ca45-4b27-8b5f-469917a4387c",
      device_id: "5b80b151-c217-4d03-b82d-1147798862b2",
      files_scope: JSON.stringify({
        version: 1,
        allowed_paths: ["**"],
        denied_paths: ["**/*.bak"],
        read_permissions: true,
        write_permissions: true,
        delete_permissions: false,
      }),
    });
    const { container } = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });

    await waitFor(() =>
      expect(infoValue(container, "Worktree")).toBe("e194aa2a-ca45-4b27-8b5f-469917a4387c"),
    );
    expect(infoTitle(container, "Worktree")).toBe("运行详情中的 worktree_id");
    expect(infoValue(container, "设备")).toBe("5b80b151-c217-4d03-b82d-1147798862b2");
    expect(infoTitle(container, "设备")).toBe("运行详情中的 device_id");
    expect(infoValue(container, "Files Scope")).toContain("**");
    expect(infoValue(container, "Files Scope")).toContain("Read on · Write on · Delete off");
    expect(infoValue(container, "Files Scope")).toContain("拒绝 **/*.bak");
    expect(infoTitle(container, "Files Scope")).toBe("运行详情中的 files_scope");
  });

  it("keeps missing, blank or malformed execution environment details unavailable", async () => {
    mockDetail({ worktree_id: "   ", device_id: undefined, files_scope: "{not-json" });
    const malformed = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });

    await waitFor(() => expect(infoValue(malformed.container, "Worktree")).toBe("未提供"));
    expect(infoTitle(malformed.container, "Worktree")).toBe("运行详情未提供 worktree_id");
    expect(infoValue(malformed.container, "设备")).toBe("未提供");
    expect(infoTitle(malformed.container, "设备")).toBe("运行详情未提供 device_id");
    expect(infoValue(malformed.container, "Files Scope")).toBe("未提供");
    expect(infoTitle(malformed.container, "Files Scope")).toBe("运行详情 files_scope 无法解析");
    malformed.unmount();

    mockDetail({ worktree_id: null, device_id: "  ", files_scope: null });
    const missing = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });
    await waitFor(() => expect(infoValue(missing.container, "Files Scope")).toBe("未提供"));
    expect(infoTitle(missing.container, "Files Scope")).toBe("运行详情未提供 files_scope");
  });

  it("renders an already parsed files scope and explicit empty permissions without inventing grants", async () => {
    mockDetail({
      files_scope: {
        allowed_paths: ["src/**", "docs/**"],
        denied_paths: [],
        read_permissions: true,
        write_permissions: false,
        delete_permissions: false,
      },
    });
    const parsed = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });
    await waitFor(() => expect(infoValue(parsed.container, "Files Scope")).toContain("src/**、docs/**"));
    expect(infoValue(parsed.container, "Files Scope")).toContain("Read on · Write off · Delete off");
    expect(infoValue(parsed.container, "Files Scope")).toContain("无拒绝路径");
    expect(infoTitle(parsed.container, "Files Scope")).toBe("运行详情中的 files_scope");
    parsed.unmount();

    mockDetail({ files_scope: {} });
    const empty = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });
    await waitFor(() => expect(infoValue(empty.container, "Files Scope")).toContain("无允许路径"));
    expect(infoValue(empty.container, "Files Scope")).toContain("Read off · Write off · Delete off");
      expect(infoValue(empty.container, "Files Scope")).toContain("无拒绝路径");
  });

  it("shows the persisted delegation roots, depth, child sequence and source links", async () => {
    const root = "root-run-00000001";
    const parent = "parent-run-0002";
    mockDetail({
      root_run_id: root,
      parent_run_id: parent,
      delegation_depth: 1,
      child_sequence: 0,
      delegation_step_id: "delegation-step-7",
    });
    const { container } = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });

    await waitFor(() => expect(lineageValue(container, "根运行")).toBe(root));
    expect(lineageValue(container, "父运行")).toBe(parent);
    expect(lineageValue(container, "委派层级")).toBe("1");
    expect(lineageValue(container, "子运行序号")).toBe("0");
    expect(lineageValue(container, "委派步骤")).toBe("delegation-step-7");
    expect(lineageTitle(container, "根运行")).toBe("运行详情中的 root_run_id");
    expect(lineageTitle(container, "父运行")).toBe("运行详情中的 parent_run_id");
    expect(lineageTitle(container, "委派层级")).toBe("运行详情中的 delegation_depth");
    expect(lineageTitle(container, "子运行序号")).toBe("运行详情中的 child_sequence");
    expect(lineageTitle(container, "委派步骤")).toBe("运行详情中的 delegation_step_id");

    fireEvent.click(screen.getByRole("button", { name: root }));
    expect(navigate).toHaveBeenCalledWith("task-detail", root);
    fireEvent.click(screen.getByRole("button", { name: parent }));
    expect(navigate).toHaveBeenCalledWith("task-detail", parent);
  });

  it("shows zero delegation values and keeps absent lineage fields unavailable", async () => {
    mockDetail({
      root_run_id: "run-1",
      parent_run_id: null,
      delegation_depth: 0,
      child_sequence: 0,
      delegation_step_id: null,
    });
    const root = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });

    await waitFor(() => expect(lineageValue(root.container, "委派层级")).toBe("0"));
    expect(lineageValue(root.container, "子运行序号")).toBe("0");
    expect(lineageValue(root.container, "根运行")).toBe("run-1");
    expect(lineageValue(root.container, "父运行")).toBe("根运行");
    expect(lineageTitle(root.container, "父运行")).toBe("运行详情中的 parent_run_id 为空");
    expect(lineageValue(root.container, "委派步骤")).toBe("未提供");
    expect(lineageTitle(root.container, "委派步骤")).toBe("运行详情未提供 delegation_step_id");
    expect(screen.queryByRole("button", { name: "run-1" })).toBeNull();
    root.unmount();

    mockDetail({
      root_run_id: null,
      parent_run_id: null,
      delegation_depth: undefined,
      child_sequence: undefined,
      delegation_step_id: undefined,
    });
    const missing = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });
    await waitFor(() => expect(lineageValue(missing.container, "根运行")).toBe("未提供"));
    expect(lineageTitle(missing.container, "根运行")).toBe("运行详情未提供 root_run_id");
    expect(lineageValue(missing.container, "委派层级")).toBe("未提供");
    expect(lineageTitle(missing.container, "委派层级")).toBe("运行详情未提供 delegation_depth");
    expect(lineageValue(missing.container, "子运行序号")).toBe("未提供");
    expect(lineageTitle(missing.container, "子运行序号")).toBe("运行详情未提供 child_sequence");
    expect(lineageValue(missing.container, "父运行")).toBe("根运行");
  });

  it("shows the persisted resume lease generation, owner and expiry", async () => {
    const expires = "2026-12-15T01:30:00Z";
    mockDetail({
      lease_generation: 2,
      resume_owner: "resume:holder-77",
      resume_lease_expires_at: expires,
    });
    const { container } = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });

    await waitFor(() => expect(infoValue(container, "租约代次")).toBe("2"));
    expect(infoValue(container, "租约持有者")).toBe("resume:holder-77");
    expect(infoValue(container, "租约到期")).toBe(fmtTime(expires));
    expect(infoTitle(container, "租约代次")).toBe("运行详情中的 lease_generation");
    expect(infoTitle(container, "租约持有者")).toBe("运行详情中的 resume_owner");
    expect(infoTitle(container, "租约到期")).toBe("运行详情中的 resume_lease_expires_at");
  });

  it("keeps generation zero and missing lease holder or expiry distinct", async () => {
    mockDetail({ lease_generation: 0, resume_owner: "   ", resume_lease_expires_at: "" });
    const unleased = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });

    await waitFor(() => expect(infoValue(unleased.container, "租约代次")).toBe("0"));
    expect(infoTitle(unleased.container, "租约代次")).toBe("运行详情中的 lease_generation");
    expect(infoValue(unleased.container, "租约持有者")).toBe("未提供");
    expect(infoTitle(unleased.container, "租约持有者")).toBe("运行详情未提供 resume_owner");
    expect(infoValue(unleased.container, "租约到期")).toBe("未提供");
    expect(infoTitle(unleased.container, "租约到期")).toBe("运行详情未提供 resume_lease_expires_at");
    unleased.unmount();

    mockDetail({});
    const missing = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });
    await waitFor(() => expect(infoValue(missing.container, "租约代次")).toBe("未提供"));
    expect(infoTitle(missing.container, "租约代次")).toBe("运行详情未提供 lease_generation");
    expect(infoValue(missing.container, "租约持有者")).toBe("未提供");
    expect(infoValue(missing.container, "租约到期")).toBe("未提供");
  });
});

describe("RunDetailPage verification summary", () => {
  function verificationField(container: HTMLElement, label: string): Element | null {
    const section = [...container.querySelectorAll("section.panel")].find(
      (panel) => panel.querySelector("h2")?.textContent === "状态分布",
    );
    const dt = [...(section?.querySelectorAll("dt") ?? [])].find(
      (item) => item.textContent?.trim() === label,
    );
    return dt?.nextElementSibling ?? null;
  }

  function mockVerificationDetail(verification_summary?: unknown) {
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === "/agent/runs/run-1") return { ...detail, verification_summary };
      if (url === "/runs/run-1/changes") return { run_id: "run-1", status: "none", files: [] };
      if (url === "/runs/run-1/deliveries") return [];
      if (url === "/runs/run-1/events?format=json&after=0&limit=500") return { events: [] };
      if (url === "/costs?execution_id=run-1&limit=500") return [];
      throw new Error(`未预期的请求 ${url}`);
    });
  }

  it("shows the persisted verification summary, its label and its source field", async () => {
    const states: Array<[string, string]> = [
      ["passed", "通过"],
      ["failed", "未通过"],
      ["mixed", "部分通过"],
      ["not_run", "未运行"],
    ];
    for (const [value, label] of states) {
      mockVerificationDetail(value);
      const view = render(<RunDetailPage runId="run-1" />);
      await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });
      await waitFor(() => expect(verificationField(view.container, "验证摘要")?.textContent).toBe(label));
      expect(verificationField(view.container, "验证摘要")?.querySelector("[title]")?.getAttribute("title")).toBe(
        "运行详情中的 verification_summary",
      );
      view.unmount();
    }
  });

  it("shows unavailable or unknown verification summaries without inventing a result", async () => {
    mockVerificationDetail(undefined);
    const missing = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });
    await waitFor(() => expect(verificationField(missing.container, "验证摘要")?.textContent).toBe("未提供"));
    expect(verificationField(missing.container, "验证摘要")?.querySelector("[title]")?.getAttribute("title")).toBe(
      "运行详情未提供 verification_summary",
    );
    missing.unmount();

    mockVerificationDetail("quorum_lost");
    const unknown = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });
    await waitFor(() => expect(verificationField(unknown.container, "验证摘要")?.textContent).toBe("quorum_lost"));
    expect(verificationField(unknown.container, "验证摘要")?.querySelector("[title]")?.getAttribute("title")).toBe(
      "运行详情中的 verification_summary",
    );
    unknown.unmount();

    mockVerificationDetail("   ");
    const blank = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });
    await waitFor(() => expect(verificationField(blank.container, "验证摘要")?.textContent).toBe("未提供"));
  });
});

describe("RunDetailPage capability snapshot", () => {
  function mockCapabilityDetail(capability_snapshot_json: unknown) {
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === "/agent/runs/run-1") return { ...detail, capability_snapshot_json };
      if (url === "/runs/run-1/changes") return { run_id: "run-1", status: "none", files: [] };
      if (url === "/runs/run-1/deliveries") return [];
      if (url === "/runs/run-1/events?format=json&after=0&limit=500") return { events: [] };
      if (url === "/costs?execution_id=run-1&limit=500") return [];
      throw new Error(`未预期的请求 ${url}`);
    });
  }

  function capabilitySection(container: HTMLElement): Element | null {
    return (
      [...container.querySelectorAll("section.panel")].find(
        (panel) => panel.querySelector("h2")?.textContent === "能力快照",
      ) ?? null
    );
  }

  function capabilityValue(container: HTMLElement, label: string): Element | null {
    const section = capabilitySection(container);
    const dt = [...(section?.querySelectorAll("dt") ?? [])].find(
      (item) => item.textContent?.trim() === label,
    );
    return dt?.nextElementSibling ?? null;
  }

  it("shows the persisted capability mode, harness, skills and tool availability counts", async () => {
    mockCapabilityDetail(
      JSON.stringify({
        generated_at: "2026-12-15T20:59:41.175358+00:00",
        mode: "auto",
        harness: "native",
        skills: [
          { id: "skill-1", name: "desktop-accept-skill", version: "1", pinned: true },
          { id: "skill-2", name: "release-notes", version: "2", pinned: false },
        ],
        tools: [
          { id: "tool-1", name: "knowledge_search", status: "available", reasons: [] },
          { id: "tool-2", name: "browser_task_create", status: "requires_approval", reasons: [] },
          { id: "tool-3", name: "local_write_file", status: "unavailable", reasons: ["not_bound"] },
          { id: "tool-4", name: "artifact_list", status: "unavailable", reasons: ["not_bound"] },
          { id: "tool-5", name: "future_tool", status: "experimental", reasons: [] },
        ],
        summary: { available: 99, requires_approval: 99, unavailable: 99, skills_selected: 99 },
      }),
    );
    const { container } = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });

    await waitFor(() => expect(capabilityValue(container, "能力模式")?.textContent).toBe("auto"));
    expect(capabilityValue(container, "能力模式")?.querySelector("[title]")?.getAttribute("title")).toBe(
      "运行详情中的 capability_snapshot_json.mode",
    );
    expect(capabilityValue(container, "Harness")?.textContent).toBe("native");
    expect(capabilityValue(container, "Harness")?.querySelector("[title]")?.getAttribute("title")).toBe(
      "运行详情中的 capability_snapshot_json.harness",
    );
    expect(capabilityValue(container, "技能快照")?.textContent).toContain("desktop-accept-skill v1 · pinned");
    expect(capabilityValue(container, "技能快照")?.textContent).toContain("release-notes v2");
    expect(
      capabilityValue(container, "技能快照")?.querySelector("code")?.getAttribute("title"),
    ).toBe("skill-1");
    expect(capabilityValue(container, "工具快照")?.textContent).toBe(
      "可用 1 · 需审批 1 · 不可用 2 · 未知 1",
    );
    expect(
      capabilityValue(container, "工具快照")?.querySelector("[title]")?.getAttribute("title"),
    ).toBe("从 capability_snapshot_json.tools 逐项统计；不采用 summary 汇总");
    expect(capabilitySection(container)?.querySelector(".more")?.textContent).toBe(
      "5 项工具 · 2 项技能",
    );
  });

  it("keeps an empty or malformed snapshot distinct from a missing capability record", async () => {
    mockCapabilityDetail(JSON.stringify({}));
    const empty = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });

    await waitFor(() => expect(capabilityValue(empty.container, "技能快照")?.textContent).toBe("无技能"));
    expect(capabilityValue(empty.container, "能力模式")?.textContent).toBe("未提供");
    expect(capabilityValue(empty.container, "能力模式")?.querySelector("[title]")?.getAttribute("title")).toBe(
      "能力快照未提供 mode",
    );
    expect(capabilityValue(empty.container, "Harness")?.textContent).toBe("未提供");
    expect(capabilityValue(empty.container, "Harness")?.querySelector("[title]")?.getAttribute("title")).toBe(
      "能力快照未提供 harness",
    );
    expect(capabilityValue(empty.container, "技能快照")?.querySelector("[title]")?.getAttribute("title")).toBe(
      "能力快照未包含 skills",
    );
    expect(capabilityValue(empty.container, "工具快照")?.textContent).toBe(
      "可用 0 · 需审批 0 · 不可用 0 · 未知 0",
    );
    expect(capabilitySection(empty.container)?.querySelector(".more")?.textContent).toBe(
      "0 项工具 · 0 项技能",
    );
    empty.unmount();

    mockCapabilityDetail(undefined);
    const missing = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });
    await waitFor(() =>
      expect(capabilitySection(missing.container)?.textContent).toContain(
        "运行详情未提供 capability_snapshot_json",
      ),
    );
    expect(capabilitySection(missing.container)?.querySelector(".more")?.textContent).toBe("未提供");
    missing.unmount();

    mockCapabilityDetail("{not-json");
    const malformed = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });
    await waitFor(() =>
      expect(capabilitySection(malformed.container)?.textContent).toContain(
        "运行详情 capability_snapshot_json 无法解析",
      ),
    );
    expect(capabilitySection(malformed.container)?.querySelector(".more")?.textContent).toBe("未提供");
  });
});

describe("RunDetailPage definition snapshot", () => {
  function mockDefinitionDetail(definition_snapshot: unknown) {
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === "/agent/runs/run-1") return { ...detail, definition_snapshot };
      if (url === "/runs/run-1/changes") return { run_id: "run-1", status: "none", files: [] };
      if (url === "/runs/run-1/deliveries") return [];
      if (url === "/runs/run-1/events?format=json&after=0&limit=500") return { events: [] };
      if (url === "/costs?execution_id=run-1&limit=500") return [];
      throw new Error(`未预期的请求 ${url}`);
    });
  }

  function definitionSection(container: HTMLElement): Element | null {
    return (
      [...container.querySelectorAll("section.panel")].find(
        (panel) => panel.querySelector("h2")?.textContent === "运行定义",
      ) ?? null
    );
  }

  function definitionValue(container: HTMLElement, label: string): Element | null {
    const section = definitionSection(container);
    const dt = [...(section?.querySelectorAll("dt") ?? [])].find(
      (item) => item.textContent?.trim() === label,
    );
    return dt?.nextElementSibling ?? null;
  }

  it("shows the persisted definition name, version, model, max steps, tools and description", async () => {
    mockDefinitionDetail(
      JSON.stringify({
        name: "Browser QA",
        agent_version: 1,
        run_model: "deepseek-flash",
        harness_id: null,
        max_steps: 12,
        description: "Verifies web pages in a real browser and publishes a verdict.",
        tools: [
          { name: "artifact_list" },
          { name: "artifact_read" },
          { name: "ask_user" },
          { name: "browser_task_cancel" },
          { name: "browser_task_create" },
          { name: "browser_task_get" },
          { name: "browser_task_get_result" },
          { name: "browser_task_list" },
          { name: "publish_artifact" },
        ],
        policy: { max_steps: 99 },
        system_prompt: "must not be rendered by the summary",
      }),
    );
    const { container } = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });

    await waitFor(() => expect(definitionValue(container, "定义名称")?.textContent).toBe("Browser QA"));
    const section = definitionSection(container);
    expect(section?.querySelector(".more")?.textContent).toBe("Browser QA v1 · 9 项工具");
    expect(
      definitionValue(container, "定义名称")?.querySelector("[title]")?.getAttribute("title"),
    ).toBe("运行详情中的 definition_snapshot.name");
    expect(definitionValue(container, "定义版本")?.textContent).toBe("v1");
    expect(
      definitionValue(container, "定义版本")?.querySelector("[title]")?.getAttribute("title"),
    ).toBe("运行详情中的 definition_snapshot.agent_version");
    expect(definitionValue(container, "定义模型")?.textContent).toBe("deepseek-flash");
    expect(
      definitionValue(container, "定义模型")?.querySelector("[title]")?.getAttribute("title"),
    ).toBe("运行详情中的 definition_snapshot.run_model");
    expect(definitionValue(container, "最大步数")?.textContent).toBe("12");
    expect(
      definitionValue(container, "最大步数")?.querySelector("[title]")?.getAttribute("title"),
    ).toBe("运行详情中的 definition_snapshot.max_steps");
    expect(definitionValue(container, "定义工具")?.textContent).toBe(
      "9 项（显示前 6 项）：artifact_list、artifact_read、ask_user、browser_task_cancel、browser_task_create、browser_task_get",
    );
    expect(
      definitionValue(container, "定义工具")?.querySelector("[title]")?.getAttribute("title"),
    ).toBe("运行详情中的 definition_snapshot.tools");
    expect(definitionValue(container, "定义说明")?.textContent).toBe(
      "Verifies web pages in a real browser and publishes a verdict.",
    );
    expect(
      definitionValue(container, "定义说明")?.querySelector("[title]")?.getAttribute("title"),
    ).toBe("运行详情中的 definition_snapshot.description");
    expect(section?.textContent).not.toContain("must not be rendered by the summary");
  });

  it("keeps empty, malformed and missing definition snapshots distinct", async () => {
    mockDefinitionDetail(JSON.stringify({}));
    const empty = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });

    await waitFor(() => expect(definitionSection(empty.container)?.querySelector(".more")?.textContent).toBe("空快照"));
    expect(definitionValue(empty.container, "定义名称")?.textContent).toBe("未提供");
    expect(
      definitionValue(empty.container, "定义名称")?.querySelector("[title]")?.getAttribute("title"),
    ).toBe("运行定义快照未提供 name");
    expect(definitionValue(empty.container, "定义版本")?.textContent).toBe("未提供");
    expect(definitionValue(empty.container, "定义模型")?.textContent).toBe("未提供");
    expect(definitionValue(empty.container, "最大步数")?.textContent).toBe("未提供");
    expect(definitionValue(empty.container, "定义工具")?.textContent).toBe("未提供");
    expect(definitionValue(empty.container, "定义说明")?.textContent).toBe("未提供");
    empty.unmount();

    mockDefinitionDetail(undefined);
    const missing = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });
    await waitFor(() =>
      expect(definitionSection(missing.container)?.textContent).toContain(
        "运行详情未提供 definition_snapshot",
      ),
    );
    expect(definitionSection(missing.container)?.querySelector(".more")?.textContent).toBe("未提供");
    missing.unmount();

    mockDefinitionDetail("{not-json");
    const malformed = render(<RunDetailPage runId="run-1" />);
    await screen.findByRole("heading", { level: 1, name: "恢复后的执行事件" });
    await waitFor(() =>
      expect(definitionSection(malformed.container)?.textContent).toContain(
        "运行详情 definition_snapshot 无法解析",
      ),
    );
    expect(definitionSection(malformed.container)?.querySelector(".more")?.textContent).toBe("未提供");
  });
});
