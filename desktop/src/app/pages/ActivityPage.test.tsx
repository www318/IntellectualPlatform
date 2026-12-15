// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { AgentRunSummary, InboxResponse } from "../../types";

const navigate = vi.fn();
vi.mock("../router", () => ({ useNavigate: () => navigate }));

const request = vi.fn();
vi.mock("../api", () => ({
  client: { request: (...args: unknown[]) => request(...args) },
}));

const { ActivityPage } = await import("./ActivityPage");

function run(overrides: Partial<AgentRunSummary> = {}): AgentRunSummary {
  return {
    id: "run-1",
    question: "缺失 Agent 的运行",
    status: "completed",
    created_at: "2026-12-05T00:00:00Z",
    updated_at: "2026-12-05T00:00:00Z",
    conversation_id: null,
    agent_id: null,
    agent_name: null,
    knowledge_base_id: "",
    knowledge_base_name: null,
    step_count: 2,
    ...overrides,
  };
}

const INBOX: InboxResponse = {
  generated_at: "2026-12-05T00:00:00Z",
  counts: { approval: 0, question: 0, failure: 0, total: 0 },
  items: [],
};

function activityRun(index: number): AgentRunSummary {
  return run({
    id: `activity-run-${String(index).padStart(3, "0")}`,
    question: `活动 ${index}`,
    step_count: index,
    created_at: new Date(Date.UTC(2026, 11, 5, 0, 0, 0) - index * 60_000).toISOString(),
    updated_at: new Date(Date.UTC(2026, 11, 5, 0, 0, 0) - index * 60_000).toISOString(),
  });
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("ActivityPage 运行元数据", () => {
  it("缺失 Agent 时显示未提供，真实 Agent 名称保持不变", async () => {
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === "/agent/runs?limit=50") {
        return [
          run(),
          run({ id: "run-2", question: "带真实 Agent 名称的运行", agent_name: "Code Explorer", step_count: 3 }),
        ];
      }
      if (url === "/inbox") return INBOX;
      throw new Error(`未预期的请求 ${url}`);
    });

    render(<ActivityPage />);

    expect(await screen.findByText("未提供 · 2 步")).toBeTruthy();
    expect(screen.getByText("Code Explorer · 3 步")).toBeTruthy();
    expect(screen.queryByText("自动路由")).toBeNull();
  });
});

describe("ActivityPage 服务端翻页", () => {
  it("只加载首 50 条运行后可按 offset 继续加载剩余运行", async () => {
    const firstPage = Array.from({ length: 50 }, (_, index) => activityRun(index + 1));
    const secondPage = Array.from({ length: 33 }, (_, index) => activityRun(index + 51));
    request.mockImplementation((path: string) => {
      if (path === "/agent/runs?limit=50") return Promise.resolve(firstPage);
      if (path === "/agent/runs?limit=50&offset=50") return Promise.resolve(secondPage);
      if (path === "/inbox") return Promise.resolve(INBOX);
      return Promise.reject(new Error(`未预期的请求 ${path}`));
    });

    render(<ActivityPage />);

    expect(await screen.findByText("活动 1")).toBeTruthy();
    expect(screen.getByText(/共 50 条 · 第 1\/3 页/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "加载更多运行" }));

    expect(await screen.findByText(/共 83 条 · 第 1\/5 页/)).toBeTruthy();
    expect(request).toHaveBeenCalledWith("/agent/runs?limit=50&offset=50");
    expect(screen.queryByRole("button", { name: "加载更多运行" })).toBeNull();
    for (let index = 0; index < 4; index += 1) {
      fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    }
    expect(await screen.findByText("活动 83")).toBeTruthy();
  });

  it("每页正好 50 条时继续加载，并在短页停止", async () => {
    const firstPage = Array.from({ length: 50 }, (_, index) => activityRun(index + 1));
    const secondPage = Array.from({ length: 50 }, (_, index) => activityRun(index + 51));
    const thirdPage = Array.from({ length: 5 }, (_, index) => activityRun(index + 101));
    request.mockImplementation((path: string) => {
      if (path === "/agent/runs?limit=50") return Promise.resolve(firstPage);
      if (path === "/agent/runs?limit=50&offset=50") return Promise.resolve(secondPage);
      if (path === "/agent/runs?limit=50&offset=100") return Promise.resolve(thirdPage);
      if (path === "/inbox") return Promise.resolve(INBOX);
      return Promise.reject(new Error(`未预期的请求 ${path}`));
    });

    render(<ActivityPage />);

    expect(await screen.findByText("活动 1")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "加载更多运行" }));
    expect(await screen.findByText(/共 100 条 · 第 1\/5 页/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "加载更多运行" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "加载更多运行" }));
    expect(await screen.findByText(/共 105 条 · 第 1\/6 页/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "加载更多运行" })).toBeNull();
    expect(
      request.mock.calls
        .map(([path]) => path)
        .filter((path) => path !== "/inbox"),
    ).toEqual([
      "/agent/runs?limit=50",
      "/agent/runs?limit=50&offset=50",
      "/agent/runs?limit=50&offset=100",
    ]);
  });

  it("加载更多失败时保留已加载运行，并可重试成功", async () => {
    const firstPage = Array.from({ length: 50 }, (_, index) => activityRun(index + 1));
    const secondPage = Array.from({ length: 33 }, (_, index) => activityRun(index + 51));
    let attempts = 0;
    request.mockImplementation((path: string) => {
      if (path === "/agent/runs?limit=50") return Promise.resolve(firstPage);
      if (path === "/agent/runs?limit=50&offset=50") {
        attempts += 1;
        if (attempts === 1) return Promise.reject(new Error("第二页读取失败"));
        return Promise.resolve(secondPage);
      }
      if (path === "/inbox") return Promise.resolve(INBOX);
      return Promise.reject(new Error(`未预期的请求 ${path}`));
    });

    render(<ActivityPage />);

    expect(await screen.findByText("活动 1")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "加载更多运行" }));
    expect(await screen.findByText("加载更多运行失败：第二页读取失败")).toBeTruthy();
    expect(screen.getByText(/共 50 条 · 第 1\/3 页/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "加载更多运行" }));
    expect(await screen.findByText(/共 83 条 · 第 1\/5 页/)).toBeTruthy();
    expect(screen.queryByText(/加载更多运行失败/)).toBeNull();
    expect(attempts).toBe(2);
  });
});
