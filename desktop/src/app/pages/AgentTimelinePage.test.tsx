// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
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
});

describe("AgentTimelinePage run status", () => {
  it("uses the run outcome label for the selected partial run and its empty-activity text", async () => {
    mockTimeline();
    render(<AgentTimelinePage runId="supervisor-1" />);

    expect(await screen.findByText(/已结束 · 部分完成/)).toBeTruthy();
    expect(document.querySelector(".agent-timeline-actions .chip")?.textContent).toBe("部分完成");
    expect(document.querySelector(".agent-current-text")?.textContent).toBe("已结束 · 部分完成");
    expect(screen.queryByText("存在缺口")).toBeNull();
  });
});
