// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { AgentConfig, AgentDirectoryEntry, AgentRunSummary, AgentTool } from "../../types";

const navigate = vi.fn();
vi.mock("../router", () => ({ useNavigate: () => navigate }));

const request = vi.fn();
vi.mock("../api", () => ({
  client: { request: (...args: unknown[]) => request(...args) },
}));

const { AgentBoardPage } = await import("./AgentBoardPage");

function run(id: string, status: string, agentId = "agent-1"): AgentRunSummary {
  return {
    id,
    question: `问答 ${id}`,
    status,
    created_at: "2026-12-05T00:00:00Z",
    updated_at: "2026-12-05T00:00:00Z",
    conversation_id: null,
    agent_id: agentId,
    agent_name: "知识助手",
    knowledge_base_id: "",
    knowledge_base_name: null,
    step_count: 2,
  };
}

function directoryAgent(id: string, name: string): AgentDirectoryEntry {
  return {
    id,
    name,
    description: `${name} 描述`,
    status: "active",
    max_steps: 8,
    is_builtin: false,
    tool_count: 1,
    skill_count: 2,
    schedule_count: 0,
    run_count: 3,
    last_run_status: "completed",
    last_run_at: "2026-12-05T00:00:00Z",
    tools: [],
  };
}

const TOOL: AgentTool = {
  tool_id: "tool-1",
  name: "search_docs",
  version: 1,
  description: "检索知识库",
  input_schema: {},
  risk_level: "LOW",
  transport: "native",
  remote_name: null,
  endpoint_url: null,
  enabled: true,
  requires_approval: false,
};

const CONFIG: AgentConfig = {
  id: "agent-1",
  name: "知识助手",
  description: "",
  max_steps: 8,
  status: "active",
  harness_id: null,
  harness_name: null,
  model_profile_id: null,
  model_profile_name: null,
  system_prompt: "你是知识助手",
  is_builtin: false,
  agent_version_id: "version-1",
  agent_version: 2,
  version_created_at: "2026-12-05T00:00:00Z",
};

function mockBoard(payload: {
  runs: AgentRunSummary[];
  agents: AgentDirectoryEntry[];
  costs?: Array<Record<string, unknown>>;
  costsByExecution?: Record<string, Array<Record<string, unknown>>>;
}): void {
  request.mockImplementation(async (path: unknown) => {
    const url = String(path);
    if (url.startsWith("/agent/runs")) return payload.runs;
    if (url === "/tool-approvals") return [];
    if (url.startsWith("/tool-executions")) return [];
    if (url.startsWith("/costs")) {
      const executionId = url.includes("execution_id=")
        ? new URLSearchParams(url.split("?")[1]).get("execution_id")
        : null;
      if (executionId) return payload.costsByExecution?.[executionId] ?? [];
      return payload.costs ?? [];
    }
    if (url === "/agents/directory") return payload.agents;
    if (url === "/harnesses") return [];
    if (url === "/model-profiles") return [];
    if (url.endsWith("/tools")) return [TOOL];
    if (url.endsWith("/config")) return CONFIG;
    return [];
  });
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("AgentBoardPage", () => {
  it("按运行状态分列展示，并支持选择 Agent 目录", async () => {
    mockBoard({
      agents: [directoryAgent("agent-1", "知识助手"), directoryAgent("agent-2", "运维助手")],
      runs: [
        run("needs", "waiting_approval"),
        run("working", "running"),
        run("done", "completed"),
        run("other", "running", "agent-2"),
      ],
    });

    render(<AgentBoardPage />);

    expect(await screen.findByText("问答 needs")).toBeTruthy();
    expect(screen.getByText("问答 working")).toBeTruthy();
    expect(screen.getByText("问答 done")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Needs You" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Working" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Done" })).toBeTruthy();

    const statRow = screen.getByText("需要你处理").closest(".stat-row") as HTMLElement;
    const statValues = Array.from(statRow.querySelectorAll(".stat-cell strong")).map(
      (node) => node.textContent,
    );
    expect(statValues).toEqual(["1", "2", "0", "1"]);

    const first = screen.getByRole("button", { name: /知识助手/ });
    const second = screen.getByRole("button", { name: /运维助手/ });
    expect(first.getAttribute("aria-pressed")).toBe("true");

    fireEvent.click(second);

    expect(second.getAttribute("aria-pressed")).toBe("true");
    expect(first.getAttribute("aria-pressed")).toBe("false");
    expect(await screen.findByRole("heading", { level: 3, name: "运维助手" })).toBeTruthy();
  });

  it("详情 Tabs 支持方向键，执行配置使用共享表单控件", async () => {
    mockBoard({ agents: [directoryAgent("agent-1", "知识助手")], runs: [run("working", "running")] });

    render(<AgentBoardPage />);

    expect(await screen.findByRole("tablist", { name: "Agent 详情标签" })).toBeTruthy();
    const toolsTab = await screen.findByRole("tab", { name: "工具绑定 1" });
    expect(screen.getByRole("tab", { name: "概览" }).getAttribute("aria-selected")).toBe("true");

    screen.getByRole("tab", { name: "概览" }).focus();
    fireEvent.keyDown(screen.getByRole("tab", { name: "概览" }), { key: "ArrowRight" });

    expect(toolsTab.getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement).toBe(toolsTab);
    expect(await screen.findByText("search_docs")).toBeTruthy();
    expect(screen.getByText("低风险 · 自动执行")).toBeTruthy();

    fireEvent.click(screen.getByRole("tab", { name: "执行配置" }));

    expect(await screen.findByLabelText("Harness")).toBeTruthy();
    expect(screen.getByLabelText("模型 Profile")).toBeTruthy();
    expect(screen.getByRole("spinbutton", { name: "最大步数" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "保存并生成新版本" })).toBeTruthy();
  });

  it("首次加载失败展示错误态，重试后恢复看板", async () => {
    let failing = true;
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url.startsWith("/agent/runs")) {
        if (failing) throw new Error("后端不可达");
        return [run("working", "running")];
      }
      if (url === "/agents/directory") return [directoryAgent("agent-1", "知识助手")];
      if (url.endsWith("/tools")) return [TOOL];
      if (url.endsWith("/config")) return CONFIG;
      return [];
    });

    render(<AgentBoardPage />);

    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("无法读取 Agent 运行");

    failing = false;
    fireEvent.click(screen.getByRole("button", { name: "重试" }));

    expect(await screen.findByText("问答 working")).toBeTruthy();
  });

  it("把 partial 运行放回已结束列，并在运行卡、目录与最近运行中使用部分完成", async () => {
    const partialAgent = {
      ...directoryAgent("agent-1", "知识助手"),
      last_run_status: "partial",
    };
    mockBoard({
      agents: [partialAgent],
      runs: [run("partial", "partial"), run("finished", "completed")],
    });

    render(<AgentBoardPage />);

    const partialCard = (await screen.findByText("问答 partial")).closest(".agent-card") as HTMLElement;
    expect(partialCard.textContent).toContain("部分完成");
    expect(partialCard.textContent).not.toContain("存在缺口");

    const statRow = screen.getByText("需要你处理").closest(".stat-row") as HTMLElement;
    const statValues = Array.from(statRow.querySelectorAll(".stat-cell strong")).map(
      (node) => node.textContent,
    );
    expect(statValues).toEqual(["0", "0", "0", "2"]);
    expect(document.querySelector(".agent-board-agent-last")?.textContent).toContain("部分完成");

    fireEvent.click(screen.getByRole("tab", { name: "最近运行 2" }));
    const runList = document.querySelector(".agent-board-run-list") as HTMLElement;
    expect(runList.querySelectorAll(":scope > button").length).toBe(2);
    expect(runList.textContent).toContain("部分完成");
    expect(screen.queryByText("存在缺口")).toBeNull();
  });

  it("缺失运行元数据时显示未提供，不猜测 Agent、知识库或模型", async () => {
    mockBoard({
      agents: [directoryAgent("agent-1", "知识助手")],
      runs: [{
        ...run("bare", "completed"),
        agent_id: null,
        agent_name: null,
        knowledge_base_id: "",
        knowledge_base_name: null,
        model: null,
        model_profile_name: null,
      }],
    });

    render(<AgentBoardPage />);

    const card = (await screen.findByText("问答 bare")).closest(".agent-card") as HTMLElement;
    const meta = Array.from(
      card.querySelectorAll(".agent-card-meta > span:not(.agent-card-sep)"),
    ).map((node) => node.textContent);
    expect(meta).toEqual(["未提供", "未提供", "未提供"]);
    expect(card.textContent).not.toContain("自动路由");
    expect(card.textContent).not.toContain("全部知识库");
    expect(card.textContent).not.toContain("默认模型");
  });

  it("按 execution_id 把成本归到运行卡，不只依赖旧 agent_run_id 字段", async () => {
    mockBoard({
      agents: [directoryAgent("agent-1", "知识助手")],
      runs: [run("run-cost", "completed")],
      costsByExecution: {
        "run-cost": [
          { execution_id: "run-cost", agent_run_id: null, amount: 0.0123, currency: "USD" },
          { execution_id: "other-run", agent_run_id: "run-cost", amount: 5, currency: "USD" },
        ],
      },
    });

    render(<AgentBoardPage />);

    const card = (await screen.findByText("问答 run-cost")).closest(".agent-card") as HTMLElement;
    expect(card.textContent).toContain("$0.01");
    expect(card.textContent).not.toContain("$5.00");
  });

  it("按每个运行读取 execution_id 成本，不被租户最近 100 条账本窗口截断", async () => {
    mockBoard({
      agents: [directoryAgent("agent-1", "知识助手")],
      runs: [run("run-older-than-window", "completed")],
      costs: [
        { execution_id: "another-run", agent_run_id: null, amount: 5, currency: "USD" },
      ],
      costsByExecution: {
        "run-older-than-window": [
          {
            execution_id: "run-older-than-window",
            agent_run_id: null,
            amount: 0.0123,
            currency: "USD",
          },
        ],
      },
    });

    render(<AgentBoardPage />);

    const card = (await screen.findByText("问答 run-older-than-window")).closest(
      ".agent-card",
    ) as HTMLElement;
    expect(card.textContent).toContain("$0.01");
    expect(card.textContent).not.toContain("$5.00");

    const costRequests = request.mock.calls
      .map(([path]) => String(path))
      .filter((url) => url.startsWith("/costs"));
    expect(costRequests).toContain(
      "/costs?execution_id=run-older-than-window&limit=500",
    );
    expect(costRequests).not.toContain("/costs?limit=100");
  });
});
