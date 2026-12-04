// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { BrowserPanel, type BrowserPanelProps } from "./panels";

afterEach(cleanup);

const tab = {
  id: "t1",
  url: "https://example.com/docs",
  title: "Example Docs",
  loading: false,
  canGoBack: true,
  canGoForward: false,
  isActive: true,
  isPinned: false,
  createdAt: 1,
};

function props(overrides: Partial<BrowserPanelProps> = {}): BrowserPanelProps {
  return {
    tabs: [tab],
    activeTab: tab,
    closedCount: 0,
    view: "page",
    draft: tab.url,
    loading: false,
    error: null,
    blocked: null,
    bookmarked: false,
    hostRef: { current: null } as BrowserPanelProps["hostRef"],
    historyEntries: [],
    historyQuery: "",
    historyLoading: false,
    bookmarks: [],
    downloads: [],
    settings: null,
    settingsSaving: false,
    settingsSaved: false,
    snapshot: null,
    snapshotLoading: false,
    audit: [],
    tasks: [],
    activeTaskCount: 0,
    selectedTaskId: null,
    taskDetail: null,
    taskError: null,
    onDraftChange: vi.fn(),
    onOpen: vi.fn(),
    onBack: vi.fn(),
    onForward: vi.fn(),
    onHome: vi.fn(),
    onReload: vi.fn(),
    onStop: vi.fn(),
    onNewTab: vi.fn(),
    onCloseTab: vi.fn(),
    onReopenTab: vi.fn(),
    onSelectTab: vi.fn(),
    onTogglePin: vi.fn(),
    onMoveTab: vi.fn(),
    onShowView: vi.fn(),
    onClose: vi.fn(),
    onBookmarkToggle: vi.fn(),
    onHistoryQueryChange: vi.fn(),
    onOpenHistory: vi.fn(),
    onDeleteHistory: vi.fn(),
    onClearHistory: vi.fn(),
    onRemoveBookmark: vi.fn(),
    onCancelDownload: vi.fn(),
    onRetryDownload: vi.fn(),
    onSettingsChange: vi.fn(),
    onSaveSettings: vi.fn(),
    onRefreshSnapshot: vi.fn(),
    onRefreshAudit: vi.fn(),
    onSelectTask: vi.fn(),
    onRefreshTasks: vi.fn(),
    onPauseTask: vi.fn(),
    onResumeTask: vi.fn(),
    onCancelTask: vi.fn(),
    onApproveTask: vi.fn(),
    egressPort: 1234,
    egressEntries: [],
    egressError: null,
    onRefreshEgress: vi.fn(),
    navIntegrity: null,
    onRefreshNavIntegrity: vi.fn(),
    onDevtools: vi.fn(),
    onDismissError: vi.fn(),
    onDismissBlocked: vi.fn(),
    ...overrides,
  };
}

describe("BrowserPanel", () => {
  it("显示标签、地址与网页宿主", () => {
    const { container } = render(<BrowserPanel {...props()} />);
    expect(screen.getByText("Example Docs")).toBeTruthy();
    expect((screen.getByPlaceholderText(/搜索或输入网址/) as HTMLInputElement).value).toBe(tab.url);
    expect(container.querySelector(".ws-browser-host")).toBeTruthy();
    expect(screen.getByTitle("后退")).toBeTruthy();
  });

  it("切换内部页面并触发回调", () => {
    const onShowView = vi.fn();
    render(<BrowserPanel {...props({ onShowView })} />);
    fireEvent.click(screen.getByText("历史"));
    expect(onShowView).toHaveBeenCalledWith("history");
    fireEvent.click(screen.getByText("Agent"));
    expect(onShowView).toHaveBeenCalledWith("agent");
  });

  it("点击标签与新建标签", () => {
    const onSelectTab = vi.fn();
    const onNewTab = vi.fn();
    render(<BrowserPanel {...props({ onSelectTab, onNewTab })} />);
    fireEvent.click(screen.getByText("Example Docs"));
    expect(onSelectTab).toHaveBeenCalledWith("t1");
    fireEvent.click(screen.getByTitle("新建标签页"));
    expect(onNewTab).toHaveBeenCalled();
  });

  it("错误与拦截提示可关闭", () => {
    const onDismissError = vi.fn();
    const onDismissBlocked = vi.fn();
    render(
      <BrowserPanel
        {...props({
          error: "连接超时",
          blocked: "仅支持 http/https",
          onDismissError,
          onDismissBlocked,
        })}
      />,
    );
    expect(screen.getByText("连接超时")).toBeTruthy();
    fireEvent.click(screen.getAllByText("关闭")[0]);
    expect(onDismissError).toHaveBeenCalled();
    fireEvent.click(screen.getAllByText("关闭")[1]);
    expect(onDismissBlocked).toHaveBeenCalled();
  });

  it("历史视图渲染记录并可删除", () => {
    const onDeleteHistory = vi.fn();
    render(
      <BrowserPanel
        {...props({
          view: "history",
          historyEntries: [
            { id: "h1", tabId: "t1", url: "https://example.com/a", title: "A 页面", visitedAt: 1 },
          ],
          onDeleteHistory,
        })}
      />,
    );
    expect(screen.getByText("A 页面")).toBeTruthy();
    fireEvent.click(screen.getByTitle("删除这条记录"));
    expect(onDeleteHistory).toHaveBeenCalledWith("h1");
  });

  it("没有地址时显示新标签页", () => {
    render(<BrowserPanel {...props({ view: "newtab", activeTab: { ...tab, url: "" } })} />);
    expect(screen.getByPlaceholderText("搜索或输入网址")).toBeTruthy();
  });
});

const budget = {
  maxSteps: 20,
  maxRuntimeSeconds: 600,
  maxTabs: 5,
  maxSnapshotBytes: 262144,
  maxRetriesPerStep: 2,
  approvalWaitSeconds: 300,
  maxConsecutiveFailures: 3,
  maxPageReadBytes: 4194304,
  maxDownloadBytes: 67108864,
  maxModelTokens: 200000,
  maxCostMicrousd: 5000000,
};

const usage = {
  actionExecutions: 2,
  pageReads: 1,
  pageReadBytes: 1024,
  snapshotBytes: 2048,
  downloadBytes: 0,
  tabsOpened: 1,
  modelTokens: 0,
  costMicrousd: 0,
  consecutiveFailures: 0,
};

function taskView(overrides: Record<string, unknown> = {}) {
  return {
    id: "bt1",
    rootRunId: "run_1",
    parentRunId: null,
    goal: "登录示例站",
    status: "running",
    maxSteps: 20,
    currentStep: 2,
    maxRuntimeSeconds: 600,
    maxTabs: 5,
    createdAt: 1,
    updatedAt: 2,
    steps: [
      {
        id: "bt1_s1",
        taskId: "bt1",
        sequence: 1,
        action: "navigate",
        input: { url: "https://example.com/login" },
        output: null,
        status: "completed",
        snapshotId: null,
        navigationId: "n1",
        attempts: 1,
        sideEffect: true,
        lastError: null,
        startedAt: 1,
        finishedAt: 2,
      },
      {
        id: "bt1_s2",
        taskId: "bt1",
        sequence: 2,
        action: "click",
        input: { ref: "e3" },
        output: null,
        status: "waitingApproval",
        snapshotId: "s1",
        navigationId: "n1",
        attempts: 0,
        sideEffect: true,
        lastError: null,
        startedAt: null,
        finishedAt: null,
      },
    ],
    budget,
    usage,
    tabIds: ["t1"],
    lastSnapshotId: "s1",
    lastNavigationId: "n1",
    lastUrl: "https://example.com/login",
    pendingApproval: {
      stepId: "bt1_s2",
      actionHash: "h1",
      tabId: "t1",
      snapshotId: "s1",
      reason: "点击「登录」按钮需要审批",
      requestedAt: 1,
      expiresAt: Date.now() + 120000,
      approvalId: null,
    },
    uncertainStepId: null,
    startedAt: 1,
    finishedAt: null,
    result: null,
    error: null,
    ...overrides,
  };
}

describe("BrowserPanel 任务视图", () => {
  it("任务按钮切换到任务视图", () => {
    const onShowView = vi.fn();
    render(<BrowserPanel {...props({ onShowView })} />);
    fireEvent.click(screen.getByText("任务"));
    expect(onShowView).toHaveBeenCalledWith("tasks");
  });

  it("渲染任务列表与状态标签", () => {
    const onSelectTask = vi.fn();
    render(
      <BrowserPanel
        {...props({
          view: "tasks",
          tasks: [
            {
              id: "bt1",
              goal: "登录示例站",
              status: "running",
              rootRunId: "run_1",
              parentRunId: null,
              currentStep: 2,
              totalSteps: 5,
              completedSteps: 1,
              failedSteps: 0,
              elapsedMs: 30000,
              usage,
              result: null,
              error: null,
            },
          ],
          onSelectTask,
        })}
      />,
    );
    expect(screen.getByText("登录示例站")).toBeTruthy();
    expect(screen.getByText("执行中")).toBeTruthy();
    fireEvent.click(screen.getByText("登录示例站"));
    expect(onSelectTask).toHaveBeenCalledWith("bt1");
  });

  it("审批卡片可批准或拒绝", () => {
    const onApproveTask = vi.fn();
    render(
      <BrowserPanel
        {...props({
          view: "tasks",
          selectedTaskId: "bt1",
          taskDetail: taskView({ status: "waitingApproval" }) as never,
          onApproveTask,
        })}
      />,
    );
    expect(screen.getByText("点击「登录」按钮需要审批")).toBeTruthy();
    fireEvent.click(screen.getByTitle("批准该步骤执行"));
    expect(onApproveTask).toHaveBeenCalledWith("bt1", "approve");
    fireEvent.click(screen.getByTitle("拒绝该步骤，任务将失败"));
    expect(onApproveTask).toHaveBeenCalledWith("bt1", "deny");
  });

  it("运行中的任务可暂停与取消", () => {
    const onPauseTask = vi.fn();
    const onCancelTask = vi.fn();
    render(
      <BrowserPanel
        {...props({
          view: "tasks",
          selectedTaskId: "bt1",
          taskDetail: taskView({ pendingApproval: null }) as never,
          onPauseTask,
          onCancelTask,
        })}
      />,
    );
    fireEvent.click(screen.getByTitle("暂停任务"));
    expect(onPauseTask).toHaveBeenCalledWith("bt1");
    fireEvent.click(screen.getByTitle("取消任务"));
    expect(onCancelTask).toHaveBeenCalledWith("bt1");
  });

  it("存在不确定步骤时恢复按钮要求人工确认", () => {
    const onResumeTask = vi.fn();
    render(
      <BrowserPanel
        {...props({
          view: "tasks",
          selectedTaskId: "bt1",
          taskDetail: taskView({
            status: "paused",
            pendingApproval: null,
            uncertainStepId: "bt1_s2",
          }) as never,
          onResumeTask,
        })}
      />,
    );
    fireEvent.click(screen.getByTitle("恢复任务；带副作用的不确定步骤只确认、不重放"));
    expect(onResumeTask).toHaveBeenCalledWith("bt1", true);
  });

  it("渲染步骤时间线与最终结果", () => {
    render(
      <BrowserPanel
        {...props({
          view: "tasks",
          selectedTaskId: "bt1",
          taskDetail: taskView({
            status: "completed",
            pendingApproval: null,
            result: { summary: "done" },
          }) as never,
        })}
      />,
    );
    expect(screen.getByText("https://example.com/login")).toBeTruthy();
    expect(screen.getByText("已完成")).toBeTruthy();
    expect(screen.getByText(/"summary": "done"/)).toBeTruthy();
  });
});

describe("BrowserPanel 网络出口视图", () => {
  it("代理运行时显示端口与放行/拦截记录", () => {
    const onRefreshEgress = vi.fn();
    render(
      <BrowserPanel
        {...props({
          view: "egress",
          egressPort: 5000,
          egressEntries: [
            {
              target: "internal.test:80",
              kind: "connect",
              allowed: false,
              reason: "出口策略禁止连接目标地址：10.0.0.1",
              createdAt: 1,
            },
            {
              target: "example.com:443",
              kind: "connect",
              allowed: true,
              reason: "pinned 93.184.216.34",
              createdAt: 2,
            },
          ],
          onRefreshEgress,
        })}
      />,
    );
    expect(screen.getByText(/受控出口代理运行中/)).toBeTruthy();
    expect(screen.getByText("拦截")).toBeTruthy();
    expect(screen.getByText("放行")).toBeTruthy();
    expect(screen.getByText("internal.test:80")).toBeTruthy();
    fireEvent.click(screen.getByText("刷新"));
    expect(onRefreshEgress).toHaveBeenCalled();
  });

  it("代理未运行时显示降级警告", () => {
    render(<BrowserPanel {...props({ view: "egress", egressPort: null })} />);
    expect(screen.getByText(/已降级为直连/)).toBeTruthy();
  });
});

describe("BrowserPanel 导航事件完整性", () => {
  it("展示归属统计与时间线", () => {
    render(
      <BrowserPanel
        {...props({
          view: "agent",
          navIntegrity: {
            tabId: "t1",
            generation: 3,
            navigationId: "nav_1",
            navStartedAt: 1,
            url: "https://example.com/docs",
            urlConfirmed: false,
            pendingUrl: null,
            eventSequence: 12,
            stats: {
              applied: 9,
              staleDropped: 2,
              unknown: 1,
              unknownDropped: 1,
              consistencyWarnings: 1,
            },
            timeline: [
              {
                sequence: 12,
                kind: "completed",
                url: "https://evil.example",
                navigationId: "nav_1",
                attribution: "unknown",
                applied: false,
                at: 2,
              },
              {
                sequence: 11,
                kind: "completed",
                url: "https://a.com",
                navigationId: "nav_0",
                attribution: "stale",
                applied: false,
                at: 1,
              },
            ],
          },
        })}
      />,
    );
    expect(screen.getByText("导航事件完整性")).toBeTruthy();
    expect(screen.getByText("地址待确认")).toBeTruthy();
    expect(screen.getByText(/迟到丢弃 2/)).toBeTruthy();
    expect(screen.getByText(/拒绝覆盖 1/)).toBeTruthy();
    expect(screen.getByText("未知")).toBeTruthy();
    expect(screen.getByText("迟到")).toBeTruthy();
  });
});
