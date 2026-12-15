// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const request = vi.fn();
const navigate = vi.fn();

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
    items: [],
    connection: "idle",
    error: "",
    cursor: 0,
    terminal: true,
    reconnect: vi.fn(),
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
});
