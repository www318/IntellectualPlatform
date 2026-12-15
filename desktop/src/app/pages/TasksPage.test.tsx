// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { AgentRunSummary } from "../../types";

const navigate = vi.fn();
vi.mock("../router", () => ({ useNavigate: () => navigate }));

const request = vi.fn();
vi.mock("../api", () => ({
  client: { request: (...args: unknown[]) => request(...args) },
  listControlTasks: vi.fn().mockResolvedValue([]),
  cancelControlTask: vi.fn(),
}));

const { TasksPage } = await import("./TasksPage");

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
