// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const navigate = vi.fn();
vi.mock("../router", () => ({ useNavigate: () => navigate }));

const request = vi.fn();
const stream = vi.fn();
vi.mock("../api", () => ({
  client: {
    request: (...args: unknown[]) => request(...args),
    stream: (...args: unknown[]) => stream(...args),
  },
}));

const { AgentCommandCenterPage } = await import("./AgentCommandCenterPage");

interface RunOverrides {
  parent_run_id?: string | null;
  agent_name?: string;
  status?: string;
  question?: string;
  child_sequence?: number;
  delegation_depth?: number;
}

function run(id: string, overrides: RunOverrides = {}) {
  return {
    id,
    run_id: id,
    parent_run_id: null,
    root_run_id: "root-1",
    delegation_step_id: null,
    child_sequence: 0,
    delegation_depth: 0,
    agent_id: `agent-${id}`,
    agent_name: "研究助手",
    status: "running",
    sandbox_profile: "standard",
    question: "分析财报",
    answer: null,
    error: null,
    created_at: "2026-12-05T10:00:00Z",
    updated_at: "2026-12-05T10:00:12Z",
    ...overrides,
  };
}

function event(sequence: number, type: string, payload: Record<string, unknown>) {
  return {
    aggregate_version: sequence,
    event_type: type,
    aggregate_id: "root-1",
    occurred_at: "2026-12-05T10:00:05Z",
    payload: { run_id: "root-1", ...payload },
  };
}

function mockCenter(options: { events?: unknown[] } = {}) {
  const root = run("root-1", { question: "分析财报", agent_name: "研究助手" });
  const child = run("child-1", {
    parent_run_id: "root-1",
    child_sequence: 0,
    delegation_depth: 1,
    agent_name: "数据助手",
    status: "completed",
    question: "汇总数据",
  });
  const events = options.events ?? [
    event(1, "agent_started", { agent_name: "研究助手" }),
    event(2, "tool_call", { tool: "search_docs", detail: "检索财报", duration_ms: 120 }),
  ];
  request.mockImplementation(async (path: unknown) => {
    const url = String(path);
    if (url.startsWith("/agent/runs")) return [root];
    if (url === "/runs/root-1/tree") {
      return { root_run_id: "root-1", runs: [root, child], count: 2 };
    }
    if (url.startsWith("/runs/root-1/events")) {
      return { events, next_after: events.length, terminal: true };
    }
    if (url.startsWith("/runs/child-1/events")) {
      return { events: [], next_after: 0, terminal: true };
    }
    throw new Error(`未预期的请求 ${url}`);
  });
  stream.mockImplementation((path: unknown) => {
    const runId = String(path).match(/\/runs\/([^/]+)\/events/)?.[1];
    const frames = runId === "root-1" ? events : [];
    return (async function* () {
      for (const item of frames) yield { data: JSON.stringify(item) };
    })();
  });
  return { child };
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("AgentCommandCenterPage", () => {
  it("渲染任务树、统计与 Inspector 页签", async () => {
    mockCenter();

    render(<AgentCommandCenterPage />);

    expect(await screen.findByRole("heading", { name: "Agent 指挥中心" })).toBeTruthy();
    expect(screen.getByText("运行中 1")).toBeTruthy();
    expect(screen.getByText("完成 1")).toBeTruthy();
    expect(screen.getByText("失败 0")).toBeTruthy();

    const canvas = await screen.findByRole("group", { name: "Agent 任务拓扑" });
    const rootNode = within(canvas).getByRole("button", { name: /研究助手/ });
    const childNode = within(canvas).getByRole("button", { name: /数据助手/ });
    expect(rootNode.getAttribute("aria-pressed")).toBe("true");
    expect(rootNode.getAttribute("tabindex")).toBe("0");
    expect(childNode.getAttribute("tabindex")).toBe("-1");

    expect(screen.getByRole("tablist", { name: "Agent 详情标签" })).toBeTruthy();
    expect(screen.getByRole("tab", { name: "概览" }).getAttribute("aria-selected")).toBe("true");

    fireEvent.click(screen.getByRole("tab", { name: "事件" }));
    expect(screen.getByRole("tab", { name: "事件" }).getAttribute("aria-selected")).toBe("true");
    const panel = screen.getByRole("tabpanel", { name: /事件/ });
    expect(within(panel).getByText("检索财报")).toBeTruthy();
  });

  it("画布节点支持方向键在拓扑中移动并保持 roving tabIndex", async () => {
    mockCenter();

    render(<AgentCommandCenterPage />);

    const canvas = await screen.findByRole("group", { name: "Agent 任务拓扑" });
    const rootNode = within(canvas).getByRole("button", { name: /研究助手/ });
    const childNode = within(canvas).getByRole("button", { name: /数据助手/ });

    rootNode.focus();
    fireEvent.keyDown(rootNode, { key: "ArrowRight" });

    expect(childNode.getAttribute("aria-pressed")).toBe("true");
    expect(childNode.getAttribute("tabindex")).toBe("0");
    expect(rootNode.getAttribute("tabindex")).toBe("-1");
    expect(document.activeElement).toBe(childNode);

    fireEvent.keyDown(childNode, { key: "ArrowLeft" });
    expect(rootNode.getAttribute("aria-pressed")).toBe("true");
    expect(document.activeElement).toBe(rootNode);

    fireEvent.keyDown(rootNode, { key: " " });
    expect(rootNode.getAttribute("aria-pressed")).toBe("true");
  });

  it("时间线筛选为空时给出显示全部动作", async () => {
    mockCenter({ events: [event(1, "tool_call", { tool: "search_docs", detail: "检索财报" })] });

    render(<AgentCommandCenterPage />);

    expect(await screen.findByText("检索财报")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "仅错误" }));

    expect(screen.getByText("没有符合筛选条件的事件")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "显示全部" }));

    expect(screen.getByText("检索财报")).toBeTruthy();
  });

  it("任务列表加载失败展示错误态，重试后恢复", async () => {
    const { child } = mockCenter();
    let failing = true;
    const success = request.getMockImplementation()!;
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url.startsWith("/agent/runs") && failing) throw new Error("后端不可达");
      return success(path);
    });

    render(<AgentCommandCenterPage />);

    expect(await screen.findByText("无法读取任务列表")).toBeTruthy();

    failing = false;
    fireEvent.click(screen.getByRole("button", { name: "重试" }));

    expect(await screen.findByRole("button", { name: /数据助手/ })).toBeTruthy();
    expect(child.status).toBe("completed");
  });
});
