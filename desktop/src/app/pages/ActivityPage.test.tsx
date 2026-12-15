// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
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
