// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const request = vi.fn();
const navigate = vi.fn();
let realtimeItems: Array<Record<string, unknown>> = [];
let realtimeConnection:
  | "idle"
  | "connecting"
  | "live"
  | "reconnecting"
  | "polling"
  | "closed"
  | "failed" = "idle";
let realtimeError = "";
const realtimeReconnect = vi.fn();

vi.mock("../api", () => ({
  client: { request: (...args: unknown[]) => request(...args) },
}));
vi.mock("../auth", () => ({
  useAuth: () => ({ user: { tenant_id: "tenant-1", id: "user-1" } }),
}));
vi.mock("../router", () => ({
  useNavigate: () => navigate,
  goBack: vi.fn(),
}));
vi.mock("../realtime/useRealtimeEvents", () => ({
  useRealtimeEvents: () => ({
    items: realtimeItems,
    connection: realtimeConnection,
    error: realtimeError,
    cursor: 0,
    terminal: true,
    reconnect: realtimeReconnect,
  }),
}));
vi.mock("./RunDeliveries", () => ({ RunDeliveries: () => null }));
vi.mock("./CreateTeamRunDialog", () => ({ CreateTeamRunDialog: () => null }));

const { TeamsPage } = await import("./TeamsPage");

const partialRun = {
  id: "team-1",
  team_name: "Browser QA Fix Loop",
  project_id: "project-1",
  supervisor_run_id: "supervisor-1",
  objective: "修复 QA 验收失败项",
  status: "partial",
  error: "未完成的任务：regression",
  created_at: "2026-12-15T01:30:04Z",
  completed_at: "2026-12-15T01:31:11Z",
  total_tokens: 0,
  total_cost_usd: 0,
  task_count: 2,
};

const board = {
  run: partialRun,
  columns: [],
  stats: { total: 2, pending: 0, running: 0, succeeded: 1, failed: 1 },
  tasks: [
    {
      id: "task-1",
      task_key: "fix",
      title: "修复验收问题",
      agent_name: "Workspace Coder",
      status: "SUCCEEDED",
      column: "succeeded",
      depends_on: [],
      child_run_id: "child-1",
    },
    {
      id: "task-2",
      task_key: "regression",
      title: "回归验收",
      agent_name: "Browser QA",
      status: "FAILED",
      column: "failed",
      depends_on: ["fix"],
      error: "验收未通过",
    },
  ],
};

function mockBoard() {
  request.mockImplementation(async (path: unknown) => {
    const url = String(path);
    if (url === "/team-runs?limit=30") return [partialRun];
    if (url === "/team-runs/team-1/board") return board;
    throw new Error(`未预期的请求 ${url}`);
  });
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  vi.useRealTimers();
  realtimeItems = [];
  realtimeConnection = "idle";
  realtimeError = "";
  realtimeReconnect.mockClear();
});

describe("TeamsPage run status", () => {
  it("uses the run outcome label for a partial Team Run in the rail and board header", async () => {
    mockBoard();
    render(<TeamsPage initialRunId="team-1" />);

    const boardMore = await screen.findByText(/部分完成 · 0 tokens/);
    expect(boardMore.textContent).not.toContain("partial");
    expect(document.querySelector(".team-run-top .chip")?.textContent).toBe("部分完成");
    expect(screen.queryByText("存在缺口")).toBeNull();
    expect(screen.queryByText("部分完成", { selector: ".chip" })).not.toBeNull();

    // Board task statuses keep their generic labels; only run outcomes move to runStatusMeta.
    expect([...document.querySelectorAll(".board-card .chip")].map((chip) => chip.textContent)).toEqual([
      "已成功",
      "失败",
    ]);
  });

  it("keeps replay position and task filter when a running board polls", async () => {
    vi.useFakeTimers();
    const runningRun = { ...partialRun, status: "running", completed_at: null };
    const runningBoard = { ...board, run: { ...board.run, ...runningRun } };
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === "/team-runs?limit=30") return [runningRun];
      if (url === "/team-runs/team-1/board") return runningBoard;
      throw new Error(`未预期的请求 ${url}`);
    });
    realtimeItems = [
      {
        event_id: "e1",
        event_type: "execution.team.started",
        tenant_id: "tenant-1",
        source: "ipx.execution",
        aggregate_id: "team-1",
        aggregate_version: 1,
        occurred_at: "2026-12-15T01:30:04Z",
        payload: {},
      },
      {
        event_id: "e2",
        event_type: "execution.task.started",
        tenant_id: "tenant-1",
        source: "ipx.execution",
        aggregate_id: "team-1",
        aggregate_version: 2,
        occurred_at: "2026-12-15T01:30:05Z",
        payload: { task_key: "regression", title: "回归验收" },
      },
      {
        event_id: "e3",
        event_type: "execution.task.completed",
        tenant_id: "tenant-1",
        source: "ipx.execution",
        aggregate_id: "team-1",
        aggregate_version: 3,
        occurred_at: "2026-12-15T01:30:06Z",
        payload: {},
      },
    ];

    render(<TeamsPage initialRunId="team-1" />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });

    const next = screen.getByRole("button", { name: "下一步" });
    fireEvent.click(next);
    expect(document.querySelector(".replay-event.active .event-seq")?.textContent).toBe("#2");
    expect(document.querySelector(".board-card.highlight")?.getAttribute("data-task-key")).toBe(
      "regression",
    );
    const boardCalls = request.mock.calls.filter(([path]) => String(path).endsWith("/board")).length;

    await act(async () => {
      await vi.advanceTimersByTimeAsync(2600);
      await Promise.resolve();
    });

    // The running board polls again, but the user's replay position and filter must survive.
    expect(
      request.mock.calls.filter(([path]) => String(path).endsWith("/board")).length,
    ).toBeGreaterThan(boardCalls);
    expect(document.querySelector(".replay-event.active .event-seq")?.textContent).toBe("#2");
    expect(document.querySelector(".board-card.highlight")?.getAttribute("data-task-key")).toBe(
      "regression",
    );
  });

  it("clears the previous board while another selected Team Run is loading", async () => {
    const nextRun = {
      ...partialRun,
      id: "team-2",
      objective: "第二个团队目标",
      status: "completed",
      error: null,
      completed_at: "2026-12-15T01:32:11Z",
    };
    const nextBoard = {
      run: nextRun,
      columns: [],
      stats: { total: 1, pending: 0, running: 0, succeeded: 1, failed: 0 },
      tasks: [
        {
          id: "task-3",
          task_key: "next",
          title: "第二个任务",
          agent_name: "Workspace Coder",
          status: "SUCCEEDED",
          column: "succeeded",
          depends_on: [],
        },
      ],
    };
    let releaseNextBoard = () => {};
    request.mockImplementation((path: unknown) => {
      const url = String(path);
      if (url === "/team-runs?limit=30") return Promise.resolve([partialRun, nextRun]);
      if (url === "/team-runs/team-1/board") return Promise.resolve(board);
      if (url === "/team-runs/team-2/board") {
        return new Promise((resolve) => {
          releaseNextBoard = () => resolve(nextBoard);
        });
      }
      return Promise.reject(new Error(`未预期的请求 ${url}`));
    });

    render(<TeamsPage initialRunId="team-1" />);
    expect(await screen.findByText("修复验收问题")).not.toBeNull();
    expect(await screen.findByText("第二个团队目标")).not.toBeNull();

    fireEvent.click(document.querySelectorAll(".team-run")[1]);

    expect(document.querySelector(".team-run.active .team-run-objective")?.textContent).toBe(
      "第二个团队目标",
    );
    expect(screen.queryByText("修复验收问题")).toBeNull();
    expect(document.querySelector(".team-board-panel")).toBeNull();
    expect(screen.getByText("正在读取看板…")).not.toBeNull();

    await act(async () => {
      releaseNextBoard();
      await Promise.resolve();
    });
    expect(await screen.findByText("第二个任务")).not.toBeNull();
    expect(screen.queryByText("修复验收问题")).toBeNull();
  });

  it("keeps the current board visible while a manual refresh is in flight", async () => {
    let boardCalls = 0;
    let releaseRefresh = () => {};
    request.mockImplementation((path: unknown) => {
      const url = String(path);
      if (url === "/team-runs?limit=30") return Promise.resolve([partialRun]);
      if (url === "/team-runs/team-1/board") {
        boardCalls += 1;
        if (boardCalls === 1) return Promise.resolve(board);
        return new Promise((resolve) => {
          releaseRefresh = () => resolve(board);
        });
      }
      return Promise.reject(new Error(`未预期的请求 ${url}`));
    });

    render(<TeamsPage initialRunId="team-1" />);
    expect(await screen.findByText("修复验收问题")).not.toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "刷新" }));
    expect(boardCalls).toBe(2);
    expect(screen.getByText("修复验收问题")).not.toBeNull();
    expect(screen.queryByText("正在读取看板…")).toBeNull();

    await act(async () => {
      releaseRefresh();
      await Promise.resolve();
    });
    expect(screen.getByText("修复验收问题")).not.toBeNull();
  });

  it("keeps replay events visible when the stream fails and offers reconnect", async () => {
    mockBoard();
    realtimeItems = [
      {
        event_id: "e1",
        event_type: "execution.team.started",
        tenant_id: "tenant-1",
        source: "ipx.execution",
        aggregate_id: "team-1",
        aggregate_version: 1,
        occurred_at: "2026-12-15T01:30:04Z",
        payload: {},
      },
      {
        event_id: "e2",
        event_type: "execution.task.started",
        tenant_id: "tenant-1",
        source: "ipx.execution",
        aggregate_id: "team-1",
        aggregate_version: 2,
        occurred_at: "2026-12-15T01:30:05Z",
        payload: { task_key: "regression", title: "回归验收" },
      },
    ];
    realtimeConnection = "failed";
    realtimeError = "事件流 HTTP 403";

    render(<TeamsPage initialRunId="team-1" />);
    expect(await screen.findByText("修复验收问题")).not.toBeNull();
    expect(document.querySelectorAll(".replay-event")).toHaveLength(2);
    const alert = screen.getByRole("alert");
    expect(alert.textContent).toContain("事件流连接失败");
    expect(alert.textContent).toContain("事件流 HTTP 403");

    fireEvent.click(screen.getByRole("button", { name: "重新连接" }));
    expect(realtimeReconnect).toHaveBeenCalledTimes(1);
  });

  it("reports an automatic recovery without hiding replay events or claiming an error", async () => {
    mockBoard();
    realtimeItems = [
      {
        event_id: "e1",
        event_type: "execution.team.started",
        tenant_id: "tenant-1",
        source: "ipx.execution",
        aggregate_id: "team-1",
        aggregate_version: 1,
        occurred_at: "2026-12-15T01:30:04Z",
        payload: {},
      },
    ];
    realtimeConnection = "reconnecting";
    realtimeError = "事件流 HTTP 503";

    const view = render(<TeamsPage initialRunId="team-1" />);
    expect(await screen.findByText("修复验收问题")).not.toBeNull();
    expect(screen.getByText("正在重连事件流")).not.toBeNull();
    expect(screen.queryByText("事件流连接失败")).toBeNull();
    expect(document.querySelectorAll(".replay-event")).toHaveLength(1);

    realtimeConnection = "polling";
    view.rerender(<TeamsPage initialRunId="team-1" />);
    expect(screen.getByText("正在重连事件流")).not.toBeNull();
    expect(document.querySelectorAll(".replay-event")).toHaveLength(1);

    realtimeItems = [];
    realtimeConnection = "closed";
    view.rerender(<TeamsPage initialRunId="team-1" />);
    expect(screen.getByText("该运行没有事件记录（可能是升级前创建的旧运行）")).not.toBeNull();
  });
});
