// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const navigate = vi.fn();
const route = vi.hoisted(() => ({ id: null as string | null }));
vi.mock("../router", () => ({ useNavigate: () => navigate, useRoute: () => ({ id: route.id }) }));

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
  root_run_id?: string | null;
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

function event(
  sequence: number,
  type: string,
  payload: Record<string, unknown>,
  runId = "root-1",
) {
  return {
    aggregate_version: sequence,
    event_type: type,
    aggregate_id: runId,
    occurred_at: "2026-12-05T10:00:05Z",
    payload: { run_id: runId, ...payload },
  };
}

function detail(runId: string, status = "running") {
  return {
    id: runId,
    question: runId === "root-1" ? "分析财报" : "汇总数据",
    status,
    permission_mode: runId === "root-1" ? "default" : "read_only",
    model: "gpt-4o",
    model_profile_name: "默认模型",
    harness_id: runId === "root-1" ? "harness-root-12345678" : null,
    approval_count: 1,
    resume_count: 0,
    steps: [],
  };
}

function mockCenter(options: { events?: unknown[]; childEvents?: unknown[] } = {}) {
  const root = run("root-1", { question: "分析财报", agent_name: "研究助手" });
  const child = run("child-1", {
    parent_run_id: "root-1",
    child_sequence: 0,
    delegation_depth: 1,
    agent_name: "数据助手",
    status: "running",
    question: "汇总数据",
  });
  const events = options.events ?? [
    event(1, "agent_started", { agent_name: "研究助手" }),
    event(2, "tool_call", { tool: "search_docs", detail: "检索财报", duration_ms: 120 }),
    event(3, "execution.usage.reported", { prompt_tokens: 120, completion_tokens: 40 }),
  ];
  const childEvents = options.childEvents ?? [
    event(1, "tool_call", { tool: "aggregate", detail: "汇总明细" }, "child-1"),
  ];
  request.mockImplementation(async (path: unknown) => {
    const url = String(path);
    if (url === "/agent/runs?limit=100&roots_only=true") return [root];
    if (url === "/agent/runs/root-1") return detail("root-1", "running");
    if (url === "/agent/runs/child-1") return detail("child-1", "running");
    if (url === "/agent/runs/root-1/files-scope-audit") {
      return [{
        agent_run_id: "root-1",
        task_id: "task-1",
        worktree_id: "wt-12345678",
        device_id: "device-1",
        operation: "read",
        normalized_path: "services/api/routers/projects.py",
        decision: "allow",
        rejection_reason: null,
        created_at: "2026-12-05T10:00:06Z",
      }];
    }
    if (url === "/agent/runs/child-1/files-scope-audit") return [];
    if (url.startsWith("/team-runs?limit=1")) return [];
    if (url === "/runs/root-1/tree") {
      return { root_run_id: "root-1", runs: [root, child], count: 2 };
    }
    if (url.startsWith("/runs/root-1/events")) {
      return { events, next_after: events.length, terminal: true };
    }
    if (url.startsWith("/runs/child-1/events")) {
      return { events: childEvents, next_after: childEvents.length, terminal: true };
    }
    if (url === "/costs?execution_id=root-1&limit=500") {
      return [{ execution_id: "root-1", agent_run_id: null, amount: 0.0123, currency: "USD" }];
    }
    if (url === "/costs?execution_id=child-1&limit=500") {
      return [{ execution_id: "child-1", agent_run_id: null, amount: 0.004, currency: "USD" }];
    }
    throw new Error(`未预期的请求 ${url}`);
  });
  stream.mockImplementation((path: unknown) => {
    const runId = String(path).match(/\/runs\/([^/]+)\/events/)?.[1];
    const frames = runId === "root-1" ? events : runId === "child-1" ? childEvents : [];
    return (async function* () {
      for (const item of frames) yield { data: JSON.stringify(item) };
    })();
  });
  return { child };
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  route.id = null;
});

describe("AgentCommandCenterPage", () => {
  it("渲染任务树、统计与 Inspector 页签", async () => {
    mockCenter();

    render(<AgentCommandCenterPage />);

    expect(await screen.findByRole("heading", { name: "Agent 指挥中心" })).toBeTruthy();
    expect(screen.getByText("运行中 2")).toBeTruthy();
    expect(screen.getByText("完成 0")).toBeTruthy();
    expect(screen.getByText("失败 0")).toBeTruthy();

    // 真实指标：Token 来自用量事件，成本账本按本次执行的 execution_id 归集。
    expect((await screen.findAllByText("160")).length).toBeGreaterThan(0);
    expect((await screen.findAllByText("$0.0123")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("默认（按策略审批）").length).toBeGreaterThan(0);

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

  it("深链接指向最近列表之外的 Team Run 时，不会被最新运行替换", async () => {
    route.id = "old-root";
    mockCenter();
    const fallback = request.getMockImplementation()!;
    const oldRoot = run("old-root", {
      root_run_id: null,
      question: "历史团队任务",
      agent_name: "Browser QA",
      status: "completed",
    });
    const oldChild = run("old-child", {
      parent_run_id: "old-root",
      root_run_id: "old-root",
      child_sequence: 0,
      delegation_depth: 1,
      question: "历史子任务",
      agent_name: "Browser QA",
      status: "completed",
    });
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === "/runs/old-root/tree") {
        return { root_run_id: "old-root", runs: [oldRoot, oldChild], count: 2 };
      }
      if (url === "/agent/runs/old-root") {
        return { ...detail("old-root", "completed"), question: "历史团队任务" };
      }
      if (url === "/agent/runs/old-root/files-scope-audit") return [];
      if (url.startsWith("/runs/old-root/events")) {
        return { events: [], next_after: 0, terminal: true };
      }
      return fallback(path);
    });

    render(<AgentCommandCenterPage />);

    const nav = await screen.findByRole("navigation", { name: "多 Agent 任务" });
    const active = await within(nav).findByRole("button", { name: /历史团队任务/ });
    expect(active.getAttribute("aria-current")).toBe("true");
    expect(request).toHaveBeenCalledWith("/agent/runs?limit=100&roots_only=true");
    expect(await screen.findByText("Agent Run #old-root · Browser QA")).toBeTruthy();
    const canvas = await screen.findByRole("group", { name: "Agent 任务拓扑" });
    expect(await within(canvas).findByRole("button", { name: /历史子任务/ })).toBeTruthy();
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

  it("折叠子树隐藏后代，展开后恢复并保留选中", async () => {
    mockCenter();

    render(<AgentCommandCenterPage />);

    const canvas = await screen.findByRole("group", { name: "Agent 任务拓扑" });
    const rootNode = within(canvas).getByRole("button", { name: /研究助手/ });
    expect(within(canvas).getByRole("button", { name: /数据助手/ })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "折叠子树" }));
    expect(within(canvas).queryByRole("button", { name: /数据助手/ })).toBeNull();
    expect(rootNode.getAttribute("aria-pressed")).toBe("true");

    fireEvent.click(screen.getByRole("button", { name: "展开子树" }));
    expect(within(canvas).getByRole("button", { name: /数据助手/ })).toBeTruthy();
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

  it("事件行不把事件发生时保存的运行状态当成当前运行状态", async () => {
    mockCenter({
      events: [
        event(1, "execution.step.started", {
          tool: "search_docs",
          detail: "检索财报",
          status: "running",
        }),
        event(2, "execution.run.succeeded", { status: "succeeded" }),
      ],
      childEvents: [],
    });

    render(<AgentCommandCenterPage />);

    expect(await screen.findByText("检索财报")).toBeTruthy();
    const feed = document.querySelector(".acc-timeline-feed") as HTMLElement;
    expect(feed.querySelectorAll(".trace-row").length).toBeGreaterThan(0);
    // payload.status 是历史快照（succeeded 运行的历史事件仍可能保存 running）。
    // 状态以泳道和 Agent 节点为准，历史事件行不应输出「运行中」或「已成功」chip。
    expect(feed.querySelectorAll(".trace-row .chip")).toHaveLength(0);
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

    const canvas = await screen.findByRole("group", { name: "Agent 任务拓扑" });
    expect(await within(canvas).findByRole("button", { name: /数据助手/ })).toBeTruthy();
    expect(child.status).toBe("running");
  });

  it("根事件流失败后保留已收到事件，并可手动重新连接", async () => {
    const received = event(1, "tool_call", {
      tool: "search_docs",
      detail: "失败前已收到的事件",
      duration_ms: 120,
    });
    mockCenter({ events: [received], childEvents: [] });
    const success = stream.getMockImplementation()!;
    let rootOpens = 0;
    stream.mockImplementation((path: unknown) => {
      if (String(path).includes("/runs/root-1/events")) {
        rootOpens += 1;
        if (rootOpens === 1) {
          return (async function* () {
            yield { data: JSON.stringify(received) };
            throw Object.assign(new Error("事件流 HTTP 403"), { status: 403 });
          })();
        }
      }
      return success(path);
    });

    render(<AgentCommandCenterPage />);

    const timeline = await screen.findByRole("region", { name: "执行时间线" });
    expect(await within(timeline).findByText("失败前已收到的事件")).toBeTruthy();
    const alert = await within(timeline).findByRole("alert");
    expect(alert.textContent).toContain("事件流 HTTP 403");
    expect(within(timeline).getByText("连接失败")).toBeTruthy();
    expect(within(timeline).getByText("失败前已收到的事件")).toBeTruthy();

    fireEvent.click(within(timeline).getByRole("button", { name: "重新连接" }));

    await waitFor(() => expect(within(timeline).queryByRole("alert")).toBeNull());
    expect(await within(timeline).findByText("失败前已收到的事件")).toBeTruthy();
    expect(rootOpens).toBe(2);
  });

  it("子运行事件流失败时保留时间线事件，重新连接会恢复根流与子流", async () => {
    const childReceived = event(1, "tool_call", {
      tool: "aggregate",
      detail: "子流失败前的事件",
    }, "child-1");
    mockCenter({ childEvents: [childReceived] });
    const success = stream.getMockImplementation()!;
    let childOpens = 0;
    stream.mockImplementation((path: unknown) => {
      if (String(path).includes("/runs/child-1/events")) {
        childOpens += 1;
        if (childOpens === 1) {
          return (async function* () {
            yield { data: JSON.stringify(childReceived) };
            throw Object.assign(new Error("子事件流 HTTP 403"), { status: 403 });
          })();
        }
      }
      return success(path);
    });

    render(<AgentCommandCenterPage />);

    const timeline = await screen.findByRole("region", { name: "执行时间线" });
    expect(await within(timeline).findByText("子流失败前的事件")).toBeTruthy();
    const alert = await within(timeline).findByRole("alert");
    expect(alert.textContent).toContain("子事件流 HTTP 403");
    expect(within(timeline).getByText("连接失败")).toBeTruthy();
    expect(within(timeline).getByRole("button", { name: "重新连接" })).toBeTruthy();
    expect(within(timeline).getByText("子流失败前的事件")).toBeTruthy();

    fireEvent.click(within(timeline).getByRole("button", { name: "重新连接" }));

    await waitFor(() => expect(within(timeline).queryByRole("alert")).toBeNull());
    expect(await within(timeline).findByText("子流失败前的事件")).toBeTruthy();
    expect(childOpens).toBe(2);
  });

  it("时间线可在全部/当前 Agent 间切换，并点击泳道与画布联动", async () => {
    mockCenter();

    render(<AgentCommandCenterPage />);

    const canvas = await screen.findByRole("group", { name: "Agent 任务拓扑" });
    const childNode = within(canvas).getByRole("button", { name: /数据助手/ });
    expect(await screen.findByText("汇总明细")).toBeTruthy();
    expect(screen.getByText("检索财报")).toBeTruthy();

    // 泳道按钮把选中切到子 Agent，范围再跟随选中只显示它的事件。
    fireEvent.click(screen.getByRole("button", { name: "泳道 数据助手" }));
    expect(childNode.getAttribute("aria-pressed")).toBe("true");

    fireEvent.click(screen.getByRole("button", { name: "当前 Agent" }));
    expect(await screen.findByText("汇总明细")).toBeTruthy();
    expect(screen.queryByText("检索财报")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "全部 Agent" }));
    expect(screen.getByText("检索财报")).toBeTruthy();
  });

  it("四区面板可收起并恢复，不丢失中央画布", async () => {
    mockCenter();

    const { container } = render(<AgentCommandCenterPage />);

    expect(await screen.findByRole("complementary", { name: "Agent 详情" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "收起 Agent 详情" })).toBeNull();
    const contextbar = container.querySelector(".acc-contextbar") as HTMLElement;
    const layoutTrigger = within(contextbar).getByRole("button", { name: "面板布局" });
    expect(layoutTrigger.getAttribute("aria-expanded")).toBe("false");
    // Focus lives on the canvas toolbar; do not duplicate it in the run context bar.
    expect(within(contextbar).queryByRole("button", { name: "聚焦" })).toBeNull();

    fireEvent.click(layoutTrigger);
    expect(layoutTrigger.getAttribute("aria-expanded")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: "收起 Agent 详情" }));
    expect(screen.queryByRole("complementary", { name: "Agent 详情" })).toBeNull();
    expect(screen.queryByRole("button", { name: "收起 Agent 详情" })).toBeNull();
    expect(screen.getByRole("group", { name: "Agent 任务拓扑" })).toBeTruthy();

    fireEvent.click(layoutTrigger);
    fireEvent.click(screen.getByRole("button", { name: "显示 Agent 详情" }));
    expect(await screen.findByRole("complementary", { name: "Agent 详情" })).toBeTruthy();
  });

  it("任务导航在服务端搜索历史运行，清空后恢复最近列表", async () => {
    mockCenter();
    const fallback = request.getMockImplementation()!;
    const historical = run("historical-1", {
      root_run_id: null,
      question: "修复闭环 历史任务",
      agent_name: "Browser QA",
      status: "completed",
    });
    const searchUrl =
      "/agent/runs?limit=100&q=%E4%BF%AE%E5%A4%8D%E9%97%AD%E7%8E%AF&roots_only=true";
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === searchUrl) return [historical];
      return fallback(path);
    });

    render(<AgentCommandCenterPage />);

    const nav = await screen.findByRole("navigation", { name: "多 Agent 任务" });
    await within(nav).findByRole("button", { name: /分析财报/ });
    const input = within(nav).getByRole("searchbox", { name: "搜索任务或 Agent" });
    fireEvent.change(input, { target: { value: " 修复闭环 " } });

    expect(await screen.findByText("正在搜索历史运行…")).toBeTruthy();
    expect(
      await within(nav).findByRole("button", { name: /修复闭环 历史任务/ }),
    ).toBeTruthy();
    expect(request).toHaveBeenCalledWith(searchUrl);
    expect(within(nav).queryByRole("button", { name: /分析财报/ })).toBeNull();

    fireEvent.change(input, { target: { value: "" } });
    expect(await within(nav).findByRole("button", { name: /分析财报/ })).toBeTruthy();
  });

  it("任务导航改搜时隐藏上一次结果，失败后也不残留旧结果", async () => {
    mockCenter();
    const fallback = request.getMockImplementation()!;
    const first = run("first-match", {
      root_run_id: null,
      question: "首次检索任务",
      agent_name: "Browser QA",
      status: "completed",
    });
    const firstUrl = `/agent/runs?limit=100&q=${encodeURIComponent("首次检索")}&roots_only=true`;
    const secondUrl = `/agent/runs?limit=100&q=${encodeURIComponent("第二次检索")}&roots_only=true`;
    let rejectSecond: ((error: Error) => void) | null = null;
    request.mockImplementation((path: unknown) => {
      const url = String(path);
      if (url === firstUrl) return [first];
      if (url === secondUrl) {
        return new Promise((_resolve, reject) => {
          rejectSecond = reject;
        });
      }
      return fallback(path);
    });

    render(<AgentCommandCenterPage />);

    const nav = await screen.findByRole("navigation", { name: "多 Agent 任务" });
    await within(nav).findByRole("button", { name: /分析财报/ });
    const input = within(nav).getByRole("searchbox", { name: "搜索任务或 Agent" });
    fireEvent.change(input, { target: { value: "首次检索" } });
    expect(await within(nav).findByRole("button", { name: /首次检索任务/ })).toBeTruthy();

    fireEvent.change(input, { target: { value: "第二次检索" } });
    expect(await screen.findByText("正在搜索历史运行…")).toBeTruthy();
    expect(within(nav).queryByRole("button", { name: /首次检索任务/ })).toBeNull();

    await waitFor(() => expect(rejectSecond).not.toBeNull());
    rejectSecond!(new Error("搜索任务失败"));
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(within(nav).queryByRole("button", { name: /首次检索任务/ })).toBeNull();
  });

  it("任务导航不把服务端按委派 Agent 命中的根运行再次过滤掉", async () => {
    mockCenter();
    const fallback = request.getMockImplementation()!;
    const delegatedRoot = run("delegated-root", {
      root_run_id: "delegated-root",
      question: "验收浏览器回归任务",
      agent_name: "Browser QA",
      status: "completed",
    });
    const searchUrl = "/agent/runs?limit=100&q=Workspace%20Coder&roots_only=true";
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === searchUrl) return [delegatedRoot];
      return fallback(path);
    });

    render(<AgentCommandCenterPage />);

    const nav = await screen.findByRole("navigation", { name: "多 Agent 任务" });
    await within(nav).findByRole("button", { name: /分析财报/ });
    fireEvent.change(within(nav).getByRole("searchbox", { name: "搜索任务或 Agent" }), {
      target: { value: "Workspace Coder" },
    });

    expect(
      await within(nav).findByRole("button", { name: /验收浏览器回归任务/ }),
    ).toBeTruthy();
    expect(within(nav).queryByRole("button", { name: /分析财报/ })).toBeNull();
  });

  it("任务导航先显示 20 条最近运行，并可按需展开其余运行", async () => {
    mockCenter();
    const fallback = request.getMockImplementation()!;
    const otherRoots = Array.from({ length: 24 }, (_, index) =>
      run(`recent-${index}`, {
        root_run_id: `recent-${index}`,
        question: `最近任务 ${index}`,
        status: "completed",
      }),
    );
    const listUrl = "/agent/runs?limit=100&roots_only=true";
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === listUrl) {
        return [
          run("root-1", { root_run_id: "root-1", question: "分析财报" }),
          ...otherRoots,
        ];
      }
      return fallback(path);
    });

    render(<AgentCommandCenterPage />);

    const nav = await screen.findByRole("navigation", { name: "多 Agent 任务" });
    await within(nav).findByRole("button", { name: /最近任务 18/ });
    expect(nav.querySelector(".acc-nav-count")?.textContent).toBe("25");
    expect(nav.querySelectorAll(".acc-run-item")).toHaveLength(20);
    expect(within(nav).queryByRole("button", { name: /最近任务 20/ })).toBeNull();

    fireEvent.click(within(nav).getByRole("button", { name: /显示更多（还有 5 条）/ }));

    expect(nav.querySelectorAll(".acc-run-item")).toHaveLength(25);
    expect(within(nav).getByRole("button", { name: /最近任务 23/ })).toBeTruthy();
    expect(within(nav).queryByRole("button", { name: /显示更多/ })).toBeNull();
  });

  it("历史搜索匹配超过 20 条时按批展开，并按完整的 28 条计数", async () => {
    mockCenter();
    const fallback = request.getMockImplementation()!;
    const matches = Array.from({ length: 28 }, (_, index) =>
      run(`match-${index}`, {
        root_run_id: `match-${index}`,
        question: `历史匹配 ${index}`,
        agent_name: "Browser QA",
        status: "completed",
      }),
    );
    const searchUrl = `/agent/runs?limit=100&q=${encodeURIComponent("历史匹配")}&roots_only=true`;
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === searchUrl) return matches;
      return fallback(path);
    });

    render(<AgentCommandCenterPage />);

    const nav = await screen.findByRole("navigation", { name: "多 Agent 任务" });
    await within(nav).findByRole("button", { name: /分析财报/ });
    fireEvent.change(within(nav).getByRole("searchbox", { name: "搜索任务或 Agent" }), {
      target: { value: "历史匹配" },
    });

    await within(nav).findByRole("button", { name: /历史匹配 19/ });
    expect(nav.querySelector(".acc-nav-count")?.textContent).toBe("28");
    expect(nav.querySelectorAll(".acc-run-item")).toHaveLength(20);
    expect(within(nav).queryByRole("button", { name: /历史匹配 20/ })).toBeNull();

    fireEvent.click(within(nav).getByRole("button", { name: /显示更多（还有 8 条）/ }));

    expect(nav.querySelectorAll(".acc-run-item")).toHaveLength(28);
    expect(within(nav).getByRole("button", { name: /历史匹配 27/ })).toBeTruthy();
    expect(within(nav).queryByRole("button", { name: /显示更多/ })).toBeNull();
  });

  it("任务导航取满首批 100 条后，按服务器 offset 加载更早一页", async () => {
    mockCenter();
    const fallback = request.getMockImplementation()!;
    const firstPage = [
      run("root-1", { root_run_id: "root-1", question: "分析财报" }),
      ...Array.from({ length: 99 }, (_, index) =>
        run(`page-1-${index}`, {
          root_run_id: `page-1-${index}`,
          question: `第一页任务 ${index}`,
          status: "completed",
        }),
      ),
    ];
    const secondPage = [
      run("page-2-0", {
        root_run_id: "page-2-0",
        question: "更早的任务 100",
        status: "completed",
      }),
    ];
    const firstUrl = "/agent/runs?limit=100&roots_only=true";
    const secondUrl = "/agent/runs?limit=100&roots_only=true&offset=100";
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === firstUrl) return firstPage;
      if (url === secondUrl) return secondPage;
      return fallback(path);
    });

    render(<AgentCommandCenterPage />);

    const nav = await screen.findByRole("navigation", { name: "多 Agent 任务" });
    await within(nav).findByRole("button", { name: /分析财报/ });
    expect(nav.querySelector(".acc-nav-count")?.textContent).toBe("100");
    expect(nav.querySelectorAll(".acc-run-item")).toHaveLength(20);

    for (let index = 0; index < 4; index += 1) {
      fireEvent.click(within(nav).getByRole("button", { name: /显示更多（还有/ }));
    }
    expect(nav.querySelectorAll(".acc-run-item")).toHaveLength(100);
    const loadMore = within(nav).getByRole("button", { name: "加载更多任务" });
    fireEvent.click(loadMore);

    expect(await within(nav).findByRole("button", { name: /更早的任务 100/ })).toBeTruthy();
    expect(request).toHaveBeenCalledWith(secondUrl);
    expect(nav.querySelector(".acc-nav-count")?.textContent).toBe("101");
    expect(nav.querySelectorAll(".acc-run-item")).toHaveLength(101);
    expect(within(nav).queryByRole("button", { name: "加载更多任务" })).toBeNull();
  });

  it("历史搜索取满首批 100 条后，也能按关键词和 offset 继续加载", async () => {
    mockCenter();
    const fallback = request.getMockImplementation()!;
    const matches = [
      run("root-1", {
        root_run_id: "root-1",
        question: "搜索分页 0",
        agent_name: "Browser QA",
        status: "completed",
      }),
      ...Array.from({ length: 99 }, (_, index) =>
        run(`search-page-1-${index}`, {
          root_run_id: `search-page-1-${index}`,
          question: `搜索分页 ${index + 1}`,
          agent_name: "Browser QA",
          status: "completed",
        }),
      ),
    ];
    const older = run("search-page-2-0", {
      root_run_id: "search-page-2-0",
      question: "搜索分页 100",
      agent_name: "Browser QA",
      status: "completed",
    });
    const searchUrl = `/agent/runs?limit=100&q=${encodeURIComponent("搜索分页")}&roots_only=true`;
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === searchUrl) return matches;
      if (url === `${searchUrl}&offset=100`) return [older];
      return fallback(path);
    });

    render(<AgentCommandCenterPage />);

    const nav = await screen.findByRole("navigation", { name: "多 Agent 任务" });
    await within(nav).findByRole("button", { name: /分析财报/ });
    fireEvent.change(within(nav).getByRole("searchbox", { name: "搜索任务或 Agent" }), {
      target: { value: "搜索分页" },
    });
    await within(nav).findByRole("button", { name: /搜索分页 19/ });
    expect(nav.querySelector(".acc-nav-count")?.textContent).toBe("100");

    for (let index = 0; index < 4; index += 1) {
      fireEvent.click(within(nav).getByRole("button", { name: /显示更多（还有/ }));
    }
    fireEvent.click(within(nav).getByRole("button", { name: "加载更多任务" }));

    expect(await within(nav).findByRole("button", { name: /搜索分页 100/ })).toBeTruthy();
    expect(request).toHaveBeenCalledWith(`${searchUrl}&offset=100`);
    expect(nav.querySelector(".acc-nav-count")?.textContent).toBe("101");
  });

  it("TeamRun 的 partial 状态按运行语义显示，并计入独立的统计", async () => {
    mockCenter();
    const fallback = request.getMockImplementation()!;
    const root = run("root-1", {
      status: "partial",
      question: "部分验收的团队任务",
      agent_name: "研究助手",
    });
    const child = run("child-1", {
      parent_run_id: "root-1",
      child_sequence: 0,
      delegation_depth: 1,
      agent_name: "数据助手",
      status: "completed",
      question: "汇总数据",
    });
    request.mockImplementation(async (path: unknown) => {
      const url = String(path);
      if (url === "/agent/runs?limit=100&roots_only=true") return [root];
      if (url === "/runs/root-1/tree") {
        return { root_run_id: "root-1", runs: [root, child], count: 2 };
      }
      return fallback(path);
    });

    const { container } = render(<AgentCommandCenterPage />);
    const contextbar = container.querySelector(".acc-contextbar") as HTMLElement;

    expect(await within(contextbar).findByText("部分完成 1")).toBeTruthy();
    expect(within(contextbar).getByText("部分完成")).toBeTruthy();
    expect(within(contextbar).getByText("完成 1")).toBeTruthy();
    expect(within(contextbar).getByText("运行中 0")).toBeTruthy();
    expect(within(contextbar).getByText("失败 0")).toBeTruthy();
    expect(within(contextbar).queryByText("存在缺口")).toBeNull();

    const canvas = await screen.findByRole("group", { name: "Agent 任务拓扑" });
    expect(
      within(canvas).getByRole("button", { name: /研究助手，部分完成/ }),
    ).toBeTruthy();
    expect(screen.queryByText("partial")).toBeNull();
  });
});
