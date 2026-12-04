import { describe, expect, it } from "vitest";

import {
  budgetPercent,
  canCancelDownload,
  canCancelTask,
  canPauseTask,
  canResumeTask,
  displayUrl,
  hostOf,
  isDownloadActive,
  isTaskActive,
  normalizeBrowserUrl,
  resolveBrowserInput,
  stepStatusLabel,
  taskStatusLabel,
  taskToSummary,
  type BrowserTaskView,
} from "./browser";

describe("normalizeBrowserUrl", () => {
  it("只放行 http/https", () => {
    expect(normalizeBrowserUrl("https://example.com/a")).toBe("https://example.com/a");
    expect(normalizeBrowserUrl("http://localhost:5173")).toBe("http://localhost:5173");
    expect(normalizeBrowserUrl("file:///etc/passwd")).toBeNull();
    expect(normalizeBrowserUrl("javascript:alert(1)")).toBeNull();
  });

  it("省略协议时本地地址默认 http，其余默认 https", () => {
    expect(normalizeBrowserUrl("localhost:5173")).toBe("http://localhost:5173");
    expect(normalizeBrowserUrl("127.0.0.1:8080/app")).toBe("http://127.0.0.1:8080/app");
    expect(normalizeBrowserUrl("cchaha.ai/start")).toBe("https://cchaha.ai/start");
  });

  it("空输入返回 null", () => {
    expect(normalizeBrowserUrl("   ")).toBeNull();
  });
});

describe("resolveBrowserInput", () => {
  it("网址按地址处理", () => {
    expect(resolveBrowserInput("example.com")).toBe("https://example.com");
    expect(resolveBrowserInput("https://example.com/x")).toBe("https://example.com/x");
  });

  it("搜索词走搜索引擎模板", () => {
    expect(resolveBrowserInput("hello world", "https://www.google.com/search?q={query}")).toBe(
      "https://www.google.com/search?q=hello%20world",
    );
    expect(resolveBrowserInput("rust tauri", "https://example.com/search?q={query}")).toBe(
      "https://example.com/search?q=rust%20tauri",
    );
  });

  it("模板缺少占位符时追加查询词", () => {
    expect(resolveBrowserInput("hello", "https://example.com/find/")).toBe(
      "https://example.com/find/hello",
    );
  });

  it("危险协议不会退化成搜索", () => {
    expect(resolveBrowserInput("javascript:alert(1)")).toBeNull();
  });
});

describe("displayUrl", () => {
  it("去掉协议与结尾斜杠", () => {
    expect(displayUrl("https://example.com/")).toBe("example.com");
    expect(hostOf("https://docs.example.com/a/b")).toBe("docs.example.com");
    expect(hostOf("not a url")).toBe("");
  });
});

describe("download status", () => {
  it("进行中的状态会继续轮询进度", () => {
    for (const status of ["created", "starting", "downloading", "cancelRequested"]) {
      expect(isDownloadActive(status)).toBe(true);
    }
    for (const status of ["completed", "failed", "cancelled"]) {
      expect(isDownloadActive(status)).toBe(false);
    }
  });

  it("只有尚未进入取消流程的下载可以请求取消", () => {
    expect(canCancelDownload("downloading")).toBe(true);
    expect(canCancelDownload("cancelRequested")).toBe(false);
    expect(canCancelDownload("completed")).toBe(false);
  });
});

function sampleTask(overrides: Partial<BrowserTaskView> = {}): BrowserTaskView {
  return {
    id: "bt1",
    rootRunId: "run_1",
    parentRunId: null,
    goal: "查天气",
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
        input: { url: "https://example.com" },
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
        action: "read_page",
        input: {},
        output: null,
        status: "uncertain",
        snapshotId: null,
        navigationId: null,
        attempts: 1,
        sideEffect: false,
        lastError: "超时",
        startedAt: 2,
        finishedAt: null,
      },
    ],
    budget: {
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
    },
    usage: {
      actionExecutions: 2,
      pageReads: 1,
      pageReadBytes: 1024,
      snapshotBytes: 2048,
      downloadBytes: 0,
      tabsOpened: 1,
      modelTokens: 0,
      costMicrousd: 0,
      consecutiveFailures: 0,
    },
    tabIds: ["t1"],
    lastSnapshotId: null,
    lastNavigationId: null,
    lastUrl: null,
    pendingApproval: null,
    uncertainStepId: "bt1_s2",
    startedAt: 1,
    finishedAt: null,
    result: null,
    error: null,
    ...overrides,
  };
}

describe("任务状态辅助", () => {
  it("终态判定与控制按钮可用性", () => {
    expect(isTaskActive("running")).toBe(true);
    expect(isTaskActive("waitingApproval")).toBe(true);
    expect(isTaskActive("completed")).toBe(false);
    expect(canPauseTask("running")).toBe(true);
    expect(canPauseTask("paused")).toBe(false);
    expect(canResumeTask("paused")).toBe(true);
    expect(canResumeTask("needsUserInput")).toBe(true);
    expect(canResumeTask("running")).toBe(false);
    expect(canCancelTask("failed")).toBe(false);
  });

  it("状态标签为中文", () => {
    expect(taskStatusLabel("waitingApproval")).toBe("等待审批");
    expect(stepStatusLabel("uncertain")).toBe("结果不确定");
  });

  it("taskToSummary 统计完成与失败步骤", () => {
    const summary = taskToSummary(sampleTask());
    expect(summary.completedSteps).toBe(1);
    // uncertain 计入失败侧，避免 UI 误报全部成功。
    expect(summary.failedSteps).toBe(1);
    expect(summary.totalSteps).toBe(2);
    expect(summary.rootRunId).toBe("run_1");
  });

  it("预算百分比可超过 100 表示超限", () => {
    expect(budgetPercent(5, 20)).toBe(25);
    expect(budgetPercent(30, 20)).toBe(150);
    expect(budgetPercent(1, 0)).toBe(0);
  });
});
