// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { AgentRunSummary } from "../../types";
import type { TaskControlSnapshot } from "../api";

const navigate = vi.fn();
vi.mock("../router", () => ({ useNavigate: () => navigate }));

const request = vi.fn();
vi.mock("../api", () => ({
  client: { request: (...args: unknown[]) => request(...args) },
  listControlTasks: vi.fn().mockResolvedValue([]),
  cancelControlTask: vi.fn(),
}));

const { TasksPage } = await import("./TasksPage");
const { listControlTasks } = await import("../api");

function run(index: number): AgentRunSummary {
  return {
    id: `run-${String(index).padStart(3, "0")}`,
    question: `任务 ${index}`,
    status: "completed",
    created_at: "2026-12-05T00:00:00Z",
    updated_at: "2026-12-05T00:00:00Z",
    conversation_id: null,
    agent_id: null,
    agent_name: "Knowledge Assistant",
    knowledge_base_id: "",
    knowledge_base_name: null,
    step_count: index,
  };
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  vi.mocked(listControlTasks).mockResolvedValue([]);
});

describe("TasksPage 分页", () => {
  it("任务列表分页展示，翻页后切换到第二页", async () => {
    request.mockResolvedValue(Array.from({ length: 25 }, (_, index) => run(index + 1)));

    render(<TasksPage />);

    expect(await screen.findByText("任务 1")).toBeTruthy();
    expect(screen.getByText(/共 25 条 · 第 1\/2 页/)).toBeTruthy();
    expect(screen.queryByText("任务 21")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "下一页" }));

    expect(screen.getByText("任务 21")).toBeTruthy();
    expect(screen.queryByText("任务 1")).toBeNull();
    expect(screen.getByText(/共 25 条 · 第 2\/2 页/)).toBeTruthy();
  });
});

describe("TasksPage 服务端翻页", () => {
  it("只加载首 100 条时可按 offset 继续加载完剩余 33 条", async () => {
    const firstPage = Array.from({ length: 100 }, (_, index) => run(index + 1));
    const secondPage = Array.from({ length: 33 }, (_, index) => run(index + 101));
    request.mockImplementation((path: string) => {
      if (path === "/agent/runs?limit=100") return Promise.resolve(firstPage);
      if (path === "/agent/runs?limit=100&offset=100") return Promise.resolve(secondPage);
      return Promise.reject(new Error(`unexpected request ${path}`));
    });

    render(<TasksPage />);

    expect(await screen.findByText("任务 1")).toBeTruthy();
    expect(screen.getByText(/共 100 条 · 第 1\/5 页/)).toBeTruthy();
    expect(screen.queryByText("任务 101")).toBeNull();
    expect(screen.getByText(/最近 100 条记录/)).toBeTruthy();
    expect(request).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: "加载更多任务" }));

    expect(await screen.findByText(/共 133 条 · 第 1\/7 页/)).toBeTruthy();
    expect(screen.getByText(/最近 133 条记录/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "加载更多任务" })).toBeNull();
    expect(request).toHaveBeenNthCalledWith(2, "/agent/runs?limit=100&offset=100");

    for (let index = 0; index < 6; index += 1) {
      fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    }
    expect(await screen.findByText("任务 133")).toBeTruthy();
  });

  it("每页正好 100 条时继续用 offset 加载下一页，并在短页停止", async () => {
    const firstPage = Array.from({ length: 100 }, (_, index) => run(index + 1));
    const secondPage = Array.from({ length: 100 }, (_, index) => run(index + 101));
    const thirdPage = Array.from({ length: 5 }, (_, index) => run(index + 201));
    request.mockImplementation((path: string) => {
      if (path === "/agent/runs?limit=100") return Promise.resolve(firstPage);
      if (path === "/agent/runs?limit=100&offset=100") return Promise.resolve(secondPage);
      if (path === "/agent/runs?limit=100&offset=200") return Promise.resolve(thirdPage);
      return Promise.reject(new Error(`unexpected request ${path}`));
    });

    render(<TasksPage />);

    expect(await screen.findByText("任务 1")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "加载更多任务" }));
    expect(await screen.findByText(/共 200 条 · 第 1\/10 页/)).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: "加载更多任务" }));
    expect(await screen.findByText(/共 205 条 · 第 1\/11 页/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "加载更多任务" })).toBeNull();
    expect(request.mock.calls.map(([path]) => path)).toEqual([
      "/agent/runs?limit=100",
      "/agent/runs?limit=100&offset=100",
      "/agent/runs?limit=100&offset=200",
    ]);
  });

  it("加载更多失败时保留已加载任务，并可重试成功", async () => {
    const firstPage = Array.from({ length: 100 }, (_, index) => run(index + 1));
    const secondPage = Array.from({ length: 33 }, (_, index) => run(index + 101));
    let attempts = 0;
    request.mockImplementation((path: string) => {
      if (path === "/agent/runs?limit=100") return Promise.resolve(firstPage);
      if (path === "/agent/runs?limit=100&offset=100") {
        attempts += 1;
        if (attempts === 1) return Promise.reject(new Error("第二页读取失败"));
        return Promise.resolve(secondPage);
      }
      return Promise.reject(new Error(`unexpected request ${path}`));
    });

    render(<TasksPage />);

    expect(await screen.findByText("任务 1")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "加载更多任务" }));
    expect(await screen.findByText(/加载更多任务失败：第二页读取失败/)).toBeTruthy();
    expect(screen.getByText(/共 100 条 · 第 1\/5 页/)).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "加载更多任务" }));
    expect(await screen.findByText(/共 133 条 · 第 1\/7 页/)).toBeTruthy();
    expect(screen.queryByText(/加载更多任务失败/)).toBeNull();
    expect(attempts).toBe(2);
  });
});

it("运行中、排队中和待审批分别显示与状态一致的任务", async () => {
  const states = ["running", "queued", "waiting_approval"];
  request.mockResolvedValue(states.map((status, i) => ({ ...run(i), status })));
  render(<TasksPage />);
  await screen.findByText("任务 0");
  for (const [index, name] of ["运行中", "排队中", "待审批"].entries()) {
    fireEvent.click(screen.getByRole("tab", { name }));
    expect(screen.getByText(`任务 ${index}`)).toBeTruthy();
    expect(screen.getAllByText(/^任务 \d+$/)).toHaveLength(1);
  }
});

it("partial 任务显示为部分完成，计入统计并可按该状态筛选", async () => {
  request.mockResolvedValue([
    { ...run(1), status: "partial", question: "部分完成的任务" },
    { ...run(2), status: "completed", question: "已完成的任务" },
  ]);
  const { container } = render(<TasksPage />);

  expect(await screen.findByText("部分完成的任务")).toBeTruthy();
  const stats = container.querySelector(".task-stat-row");
  expect(stats?.textContent).toMatch(/部分完成\s*1/);
  expect(stats?.textContent).not.toContain("存在缺口");
  const rowChips = Array.from(container.querySelectorAll(".task-table .chip")).map((chip) => chip.textContent);
  expect(rowChips).toContain("部分完成");
  expect(rowChips).not.toContain("存在缺口");

  fireEvent.click(screen.getByRole("tab", { name: "部分完成" }));
  expect(screen.getByText("部分完成的任务")).toBeTruthy();
  expect(screen.queryByText("已完成的任务")).toBeNull();
});

it("缺失 Agent 的运行行与任务树都显示未提供，而不是自动路由", async () => {
  request.mockResolvedValue([{
    ...run(1),
    agent_id: null,
    agent_name: null,
    question: "列表中的缺失 Agent",
  }]);
  const task: TaskControlSnapshot = {
    id: "task-missing-agent",
    kind: "agent.run",
    status: "completed",
    created_at: "2026-12-05T00:00:00Z",
    next_sequence: 0,
    question_preview: "任务树中的缺失 Agent",
    actions: {},
  };
  vi.mocked(listControlTasks).mockResolvedValue([task]);

  render(<TasksPage />);

  const runTitle = await screen.findByText("列表中的缺失 Agent");
  const runRow = runTitle.closest("tr") as HTMLElement;
  expect(runRow.textContent).toContain("未提供");
  expect(runRow.textContent).not.toContain("自动路由");

  const taskTitle = await screen.findByText("任务树中的缺失 Agent");
  const taskRow = taskTitle.closest(".trow") as HTMLElement;
  expect(taskRow.querySelector(".who")?.textContent).toBe("未提供");
  expect(taskRow.textContent).not.toContain("自动路由");
});
