// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { ApiError } from "@ipx/ui-contract";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { TeamBoard } from "../types";
import type { RunDeliveryAttempt } from "./pages/RunDeliveries";
import type { RecoveryEntry } from "./recovery";

const request = vi.fn();
vi.mock("./api", () => ({ client: { request: (...args: unknown[]) => request(...args) } }));

const { RecoveryResume } = await import("./RecoveryResume");

const entry: RecoveryEntry = {
  format_version: 1,
  tenant_id: "tenant-a",
  user_id: "user-a",
  project_id: "project-1",
  run_id: "run-1",
  view: "teams",
  last_event_seq: 8,
  last_status: "completed",
  last_synced_at: "2026-12-15T10:00:00.000Z",
};

function attempt(no: number, status: string, createdAt: string): RunDeliveryAttempt {
  return {
    id: `attempt-${no}`,
    run_id: "run-1",
    attempt_no: no,
    status,
    created_at: createdAt,
    build: { version: `fix-loop-${no}`, sha256: `${no}`.repeat(32) },
    plan: { kind: "browser-qa-fix-loop" },
  };
}

function board(status = "completed", taskStatus = "completed"): TeamBoard {
  return {
    run: {
      id: "run-1",
      team_id: "team-1",
      project_id: "project-1",
      team_name: "团队",
      supervisor_run_id: "supervisor-1",
      objective: "修复计数",
      status,
      error: "",
      created_at: "2026-12-15T09:00:00.000Z",
      completed_at: null,
      files_scope: null,
      total_tokens: 0,
      total_cost_usd: 0,
    },
    columns: { pending: [], running: [], succeeded: [], failed: [] },
    stats: { total: 1, pending: 0, running: 0, succeeded: 1, failed: 0 },
    tasks: [
      {
        id: "task-1",
        task_key: "fix",
        title: "修复减号",
        instruction: "",
        agent_id: null,
        agent_name: null,
        status: taskStatus,
        column: "succeeded",
        depends_on: [],
        child_run_id: "child-1",
        result_summary: "完成",
        error: null,
        started_at: null,
        completed_at: "2026-12-15T09:30:00.000Z",
        worktree: { id: "worktree-1", branch: "ipx/fix-loop-demo", status: "active", device_id: "device-1" },
      },
    ],
  };
}

function renderCard(entries: RecoveryEntry[] = [entry]) {
  const onOpenRun = vi.fn();
  const onDismiss = vi.fn();
  return {
    onOpenRun,
    ...render(
      <RecoveryResume
        open
        entries={entries}
        onClose={() => undefined}
        onDismiss={onDismiss}
        onOpenRun={onOpenRun}
      />,
    ),
  };
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("RecoveryResume", () => {
  it("只读加载服务端事实，展示通过交付并进入原 Team Run", async () => {
    request.mockImplementation(async (path: string) => {
      if (path === "/team-runs/run-1/board") return board();
      if (path === "/runs/run-1/deliveries") return [attempt(1, "passed", "2026-12-15T10:00:00Z")];
      if (path === "/projects/project-1") return { id: "project-1", name: "计数器项目" };
      throw new Error(`unexpected path ${path}`);
    });
    const { onOpenRun } = renderCard();

    expect(await screen.findByText("上次交付已通过")).toBeTruthy();
    expect(screen.getByText("计数器项目")).toBeTruthy();
    expect(screen.getByText(/ipx\/fix-loop-demo/)).toBeTruthy();
    expect(screen.getByText("修复减号")).toBeTruthy();
    expect(screen.getByText(/最新尝试 1 · 通过 · fix-loop-1/)).toBeTruthy();
    expect(request.mock.calls.every(([, options]) => options === undefined)).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: "查看交付与证据" }));
    expect(onOpenRun).toHaveBeenCalledWith("run-1");
  });

  it("最新尝试失败时显示需要决定，旧通过不会覆盖它", async () => {
    request.mockImplementation(async (path: string) => {
      if (path === "/team-runs/run-1/board") return board("completed");
      if (path === "/runs/run-1/deliveries") {
        return [
          attempt(1, "passed", "2026-12-15T10:00:00Z"),
          attempt(2, "failed", "2026-12-15T10:10:00Z"),
        ];
      }
      if (path === "/projects/project-1") return { id: "project-1", name: "计数器项目" };
      throw new Error(`unexpected path ${path}`);
    });
    renderCard();

    expect(await screen.findByText("最新交付未通过")).toBeTruthy();
    expect(screen.getByText(/最近通过为尝试 1，但最新尝试 2 未通过/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "查看失败记录" })).toBeTruthy();
  });

  it("原运行 404 时说明不可用，重试会重新只读核对", async () => {
    request
      .mockRejectedValueOnce(new ApiError("not found", 404))
      .mockImplementation(async (path: string) => {
        if (path === "/team-runs/run-1/board") return board();
        if (path === "/runs/run-1/deliveries") return [attempt(1, "passed", "2026-12-15T10:00:00Z")];
        if (path === "/projects/project-1") return { id: "project-1", name: "计数器项目" };
        throw new Error(`unexpected path ${path}`);
      });
    renderCard();

    expect(await screen.findByText("原运行已不可用")).toBeTruthy();
    expect(screen.getByText(/上次同步/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "重新验证" }));
    expect(await screen.findByText("上次交付已通过")).toBeTruthy();
  });

  it("交付读取失败不声称通过，并提示重新核对", async () => {
    request.mockImplementation(async (path: string) => {
      if (path === "/team-runs/run-1/board") return board("completed");
      if (path === "/runs/run-1/deliveries") throw new ApiError("denied", 403);
      if (path === "/projects/project-1") return { id: "project-1", name: "计数器项目" };
      throw new Error(`unexpected path ${path}`);
    });
    renderCard();

    expect(await screen.findByText("需要决定：上次操作可能已经执行")).toBeTruthy();
    expect(screen.getByText(/交付记录读取失败，无法确认最新尝试/)).toBeTruthy();
    expect(screen.queryByText("上次交付已通过")).toBeNull();
  });

  it("服务不可达时保留上次同步时间并可重新只读验证", async () => {
    request
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockImplementation(async (path: string) => {
        if (path === "/team-runs/run-1/board") return board();
        if (path === "/runs/run-1/deliveries") return [attempt(1, "passed", "2026-12-15T10:00:00Z")];
        if (path === "/projects/project-1") return { id: "project-1", name: "计数器项目" };
        throw new Error(`unexpected path ${path}`);
      });
    renderCard();

    expect(await screen.findByText("服务暂不可达，未确认原任务状态")).toBeTruthy();
    expect(screen.getByText(/Failed to fetch/)).toBeTruthy();
    expect(screen.getByText(/上次同步/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "重新验证" }));
    expect(await screen.findByText("上次交付已通过")).toBeTruthy();
  });

  it("多入口时切换任务会加载对应 Team Run，不在旧数据上展示新入口", async () => {
    request.mockImplementation(async (path: string) => {
      if (path === "/team-runs/run-1/board") return board();
      if (path === "/team-runs/run-2/board") return { ...board("running"), run: { ...board("running").run, id: "run-2" } };
      if (path === "/runs/run-1/deliveries") return [attempt(1, "passed", "2026-12-15T10:00:00Z")];
      if (path === "/runs/run-2/deliveries") return [];
      if (path.startsWith("/projects/")) return { id: "project-1", name: "计数器项目" };
      throw new Error(`unexpected path ${path}`);
    });
    renderCard([entry, { ...entry, run_id: "run-2", last_synced_at: "2026-12-15T09:00:00.000Z" }]);

    expect(await screen.findByText("上次交付已通过")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /run-2/ }));
    expect(await screen.findByText("原任务仍在后台运行")).toBeTruthy();
    await waitFor(() => expect(request).toHaveBeenCalledWith("/team-runs/run-2/board"));
  });

  it("partial TeamRun 在恢复卡片中使用运行结果文案，并继续要求人工决定", async () => {
    request.mockImplementation(async (path: string) => {
      if (path === "/team-runs/run-1/board") return board("partial");
      if (path === "/runs/run-1/deliveries") return [];
      if (path === "/projects/project-1") return { id: "project-1", name: "计数器项目" };
      throw new Error(`unexpected path ${path}`);
    });
    renderCard([{ ...entry, last_status: "partial" }]);

    expect(await screen.findByText("运行状态 · 部分完成")).toBeTruthy();
    expect(screen.getByText("需要决定：上次操作可能已经执行")).toBeTruthy();
    expect(screen.queryByText(/存在缺口/)).toBeNull();
  });
});

it("断网隐藏旧结论，重新联网后只读核对最新失败和历史通过", async () => {
  let failed = false;
  request.mockImplementation(async (path: string) => {
    if (path.endsWith("/board")) return board();
    if (path.endsWith("/deliveries")) {
      const previous = attempt(1, "passed", "2026-12-14");
      return failed ? [attempt(2, "failed", "2026-12-15"), previous] : [previous];
    }
    return { id: entry.project_id, name: "原项目" };
  });
  renderCard();
  await screen.findByText("上次交付已通过");
  fireEvent(window, new Event("offline"));
  await screen.findByText(/当前离线/);
  expect(screen.queryByText("原项目")).toBeNull();
  failed = true;
  fireEvent(window, new Event("online"));
  await screen.findByText(/最近通过为尝试 1，但最新尝试 2 未通过/);
  expect(screen.queryByText("上次交付已通过")).toBeNull();
  expect(request.mock.calls.every(([, options]) => options === undefined)).toBe(true);
});

it("项目关联不一致时不读取其他项目或交付", async () => {
  const team = board();
  team.run.project_id = "wrong-project";
  request.mockResolvedValue(team);
  renderCard();
  await screen.findByText("当前账号无权查看这条运行");
  expect(request).toHaveBeenCalledTimes(1);
});

it("已移除的工作树只展示历史，不会创建目录", async () => {
  const team = board();
  team.tasks[0].worktree!.status = "removed";
  const delivery = attempt(1, "passed", "2026-12-15");
  delivery.build!.worktreeId = "worktree-1";
  request.mockResolvedValueOnce(team).mockResolvedValueOnce([delivery]).mockResolvedValueOnce({});
  renderCard();
  await screen.findByText(/原工作树已移除/);
  expect(screen.queryByText("只读核对当前目录")).toBeNull();
});

it("交付记录串入其他运行时隐藏内容并允许重新核对", async () => {
  const wrong = { ...attempt(1, "passed", "2026-12-15"), run_id: "other" };
  request.mockResolvedValueOnce(board()).mockResolvedValueOnce([wrong]).mockResolvedValueOnce({})
    .mockResolvedValueOnce(board()).mockResolvedValueOnce([attempt(2, "passed", "2026-12-15")])
    .mockResolvedValueOnce({});
  renderCard();
  const retry = await screen.findByRole("button", { name: "重新核对交付" });
  expect(screen.queryByText(/fix-loop-1/)).toBeNull();
  fireEvent.click(retry);
  await screen.findByText(/最新尝试 2 · 通过/);
});
