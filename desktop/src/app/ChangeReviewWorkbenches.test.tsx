// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ApiError } from "@ipx/ui-contract";

import type {
  ChangeReviewDigest,
  ChangeReviewSession,
  ConflictDetailResponse,
  ConflictGroup,
  DecisionRunSummary,
  ReviewDetailResponse,
  ReviewQueueResponse,
} from "./change-reviews-api";

const navigate = vi.hoisted(() => vi.fn());
vi.mock("./router", () => ({
  useNavigate: () => navigate,
  goBack: vi.fn(),
}));

const useChangeReviewDigest = vi.fn();
const useChangeReviewSession = vi.fn();
const useHumanReviewQueue = vi.fn();
const useHumanReviewDetail = vi.fn();
const useHumanReviewHistory = vi.fn();
const useConflictDetail = vi.fn();
const useDecisionRuns = vi.fn();
const useSessionDiff = vi.fn();
vi.mock("./hooks/useChangeReviews", () => ({
  useChangeReviewDigest: () => useChangeReviewDigest(),
  useChangeReviewSession: (id: unknown) => useChangeReviewSession(id),
  useHumanReviewQueue: (id: unknown, status: unknown) => useHumanReviewQueue(id, status),
  useHumanReviewDetail: (id: unknown, assignment: unknown) => useHumanReviewDetail(id, assignment),
  useHumanReviewHistory: (id: unknown, assignment: unknown) => useHumanReviewHistory(id, assignment),
  useConflictDetail: (id: unknown, conflict: unknown) => useConflictDetail(id, conflict),
  useDecisionRuns: (id: unknown) => useDecisionRuns(id),
  useSessionDiff: (id: unknown) => useSessionDiff(id),
}));

const useChangeReviewEventStream = vi.fn();
vi.mock("./change-review-events", () => ({
  useChangeReviewEventStream: (...args: unknown[]) => useChangeReviewEventStream(...args),
  summarizeEvents: () => ({
    started: false,
    finished: false,
    failed: false,
    runningTasks: [],
    finishedTasks: [],
    failedTasks: [],
    promptTokens: 0,
    completionTokens: 0,
  }),
  eventLabel: (type: string) => type,
  connectionLabel: (state: string) => state,
}));

const submitHumanVerdict = vi.fn();
const createHumanReview = vi.fn();
const withdrawHumanReview = vi.fn();
const arbitrateConflict = vi.fn();
vi.mock("./change-reviews-api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./change-reviews-api")>();
  return {
    ...actual,
    submitHumanVerdict: (...args: unknown[]) => submitHumanVerdict(...args),
    createHumanReview: (...args: unknown[]) => createHumanReview(...args),
    withdrawHumanReview: (...args: unknown[]) => withdrawHumanReview(...args),
    arbitrateConflict: (...args: unknown[]) => arbitrateConflict(...args),
  };
});

const { ChangeReviewDashboardPage } = await import("./ChangeReviewDashboardPage");
const { ChangeReviewConflictsPage } = await import("./ChangeReviewConflictsPage");
const { ChangeReviewHumanReviewPage } = await import("./ChangeReviewHumanReviewPage");
const { ChangeReviewTracePage } = await import("./ChangeReviewTracePage");
const { ChangeReviewDiffPanel } = await import("./ChangeReviewDiffPanel");

const SESSION: ChangeReviewSession = {
  id: "session-1",
  digestId: "digest-1",
  rootRunId: null,
  teamId: null,
  strategy: "full",
  status: "completed",
  totalFiles: 2,
  reviewedFiles: 2,
  findingCount: 1,
  costUsd: 0.01,
  createdAt: "2026-12-04T00:00:00Z",
  completedAt: "2026-12-04T00:01:00Z",
};

const RUN: DecisionRunSummary = {
  id: "run-1",
  sessionId: "session-1",
  status: "SUCCEEDED",
  totalFindings: 1,
  confirmedCount: 1,
  rejectedCount: 0,
  needsHumanCount: 0,
  decisionCount: 1,
  startedAt: "2026-12-04T00:00:00Z",
  completedAt: "2026-12-04T00:01:00Z",
  createdAt: "2026-12-04T00:00:00Z",
};

const DIGEST: ChangeReviewDigest = {
  sessions: 4,
  runningSessions: 1,
  decisions: { total: 9, proposed: 6, validated: 3 },
  findings: 12,
  conflicts: 2,
  humanDecisions: 1,
  needsHuman: 2,
  recentSessions: [SESSION],
};

const CONFLICT: ConflictGroup = {
  id: "conflict-1",
  conflictType: "SEVERITY_DISAGREEMENT",
  canonicalFindingId: null,
  status: "RESOLVED",
  resolution: "CONFIRMED",
  resolutionReason: "diff evidence supports the higher severity",
  version: 1,
  createdAt: "2026-12-04T00:00:00Z",
  members: [
    { findingId: "finding-a", role: "security" },
    { findingId: "finding-b", role: "performance" },
  ],
};

const CONFLICT_DETAIL: ConflictDetailResponse = {
  id: "conflict-1",
  sessionId: "session-1",
  conflictType: "SEVERITY_DISAGREEMENT",
  status: "RESOLVED",
  canonicalFindingId: null,
  resolution: "CONFIRMED",
  resolutionReason: "diff evidence supports the higher severity",
  version: 1,
  createdAt: "2026-12-04T00:00:00Z",
  resolvedAt: "2026-12-04T00:01:00Z",
  memberCount: 2,
  members: [
    {
      findingId: "finding-a",
      role: "security",
      finding: {
        id: "finding-a",
        category: "SECURITY",
        severity: "HIGH",
        title: "Unverified token",
        description: "d",
        filePath: "src/auth.py",
        startLine: 3,
        endLine: 3,
        quote: "verify(user)",
        verificationStatus: "EVIDENCE_VALID",
      },
      decisions: [
        {
          id: "decision-a",
          decisionRunId: "run-1",
          sequence: 1,
          verdict: "CONFIRMED",
          severity: "HIGH",
          confidence: 0.9,
          stage: "PROPOSED",
          reviewerExecutionId: null,
          createdAt: "2026-12-04T00:00:00Z",
        },
      ],
      evidence: [
        {
          id: "ev-1",
          filePath: "src/auth.py",
          startLine: 3,
          endLine: 3,
          quote: "verify(user)",
          type: "diff",
          validationStatus: "VALID",
          excerptHash: null,
        },
      ],
    },
    {
      findingId: "finding-b",
      role: "performance",
      finding: null,
      decisions: [],
      evidence: [],
    },
  ],
  resolutions: [],
  resolutionHistory: [],
  arbitrations: [],
};

const QUEUE: ReviewQueueResponse = {
  sessionId: "session-1",
  limit: 100,
  offset: 0,
  items: [
    {
      id: "assignment-1",
      sessionId: "session-1",
      decisionId: "decision-1",
      status: "PENDING",
      assignedUserId: null,
      version: 3,
      createdBy: "user-1",
      createdAt: "2026-12-04T00:00:00Z",
      updatedAt: "2026-12-04T00:00:00Z",
      decisionVerdict: "NEEDS_HUMAN",
      decisionStage: "PROPOSED",
      findingTitle: "Ambiguous authorization",
      latestHumanDecision: null,
    },
  ],
};

const REVIEW_DETAIL: ReviewDetailResponse = {
  assignment: QUEUE.items[0],
  decision: {
    id: "decision-1",
    decisionRunId: "run-1",
    findingId: "finding-1",
    verdict: "NEEDS_HUMAN",
    severity: "HIGH",
    confidence: 0.5,
    stage: "PROPOSED",
    sequence: 3,
    reasoningSummary: "ambiguous",
    createdAt: "2026-12-04T00:00:00Z",
  },
  finding: {
    id: "finding-1",
    category: "SECURITY",
    severity: "HIGH",
    title: "Ambiguous authorization",
    description: "d",
    filePath: "src/auth.py",
    startLine: 3,
    endLine: 3,
    quote: "verify(user)",
    verificationStatus: "EVIDENCE_VALID",
  },
  evidence: [
    {
      id: "ev-1",
      filePath: "src/auth.py",
      startLine: 3,
      endLine: 3,
      quote: "verify(user)",
      type: "diff",
      validationStatus: "VALID",
      excerptHash: null,
    },
  ],
  reviewerExecution: null,
  conflictResolutions: [],
  humanDecisions: [],
  history: [],
  audit: [
    {
      id: "audit-1",
      actorUserId: "user-1",
      action: "assignment_created",
      previousStatus: null,
      newStatus: "PENDING",
      version: 3,
      requestId: null,
      detail: {},
      createdAt: "2026-12-04T00:00:00Z",
    },
  ],
  validationHistory: [],
  canSubmit: true,
};

function state<T>(data: T | null, loading = false, error = "") {
  return { data, loading, error, reload: vi.fn().mockResolvedValue(undefined) };
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

beforeEach(() => {
  useChangeReviewEventStream.mockReturnValue({
    events: [],
    connection: "closed",
    error: "",
    lastSequence: 0,
    terminal: true,
    reconnect: vi.fn(),
  });
  useHumanReviewHistory.mockReturnValue(state(null));
});

describe("Dashboard", () => {
  it("全部指标来自汇总接口", () => {
    useChangeReviewDigest.mockReturnValue(state(DIGEST));
    render(<ChangeReviewDashboardPage />);

    expect(screen.getByText("4")).toBeTruthy();
    expect(screen.getByText("9")).toBeTruthy();
    expect(screen.getByText(/已提议 6 · 已验证 3/)).toBeTruthy();
    expect(screen.getByText(/需人工 2/)).toBeTruthy();
  });

  it("入口导航统一跳转到会话列表", () => {
    useChangeReviewDigest.mockReturnValue(state(DIGEST));
    render(<ChangeReviewDashboardPage />);

    fireEvent.click(screen.getByRole("tab", { name: "全部会话" }));
    expect(navigate).toHaveBeenCalledWith("change-reviews");
  });

  it("页签支持方向键切换且暴露 aria-selected", () => {
    useChangeReviewDigest.mockReturnValue(state(DIGEST));
    render(<ChangeReviewDashboardPage />);

    const tablist = screen.getByRole("tablist", { name: "变更审查入口" });
    expect(screen.getByRole("tab", { name: "概览" }).getAttribute("aria-selected")).toBe("true");
    fireEvent.keyDown(tablist, { key: "ArrowRight" });
    expect(navigate).toHaveBeenCalledWith("change-review-new");
  });

  it("审阅列表使用自适应行布局而非任务表网格", () => {
    useChangeReviewDigest.mockReturnValue(state(DIGEST));
    render(<ChangeReviewDashboardPage />);

    expect(document.querySelector(".trow")).toBeNull();
    expect(document.querySelector(".cr-row .cr-row-main")).toBeTruthy();
  });

  it("汇总失败展示错误并可重试", () => {
    const digest = state(null, false, "汇总接口不可用");
    useChangeReviewDigest.mockReturnValue(digest);
    render(<ChangeReviewDashboardPage />);

    expect(screen.getByRole("alert").textContent).toContain("汇总接口不可用");
    fireEvent.click(screen.getByRole("button", { name: "重试" }));
    expect(digest.reload).toHaveBeenCalled();
  });
});

describe("Diff Viewer", () => {
  it("Diff 行使用语义类而非内联颜色", () => {
    useSessionDiff.mockReturnValue(
      state({
        sessionId: "session-1",
        files: [
          {
            path: "src/auth.py",
            status: "modified",
            additions: 1,
            deletions: 1,
            diff: "@@ -1,2 +1,2 @@\n-old\n+new\n context",
          },
        ],
      }),
    );
    render(<ChangeReviewDiffPanel sessionId="session-1" />);

    expect(document.querySelectorAll(".cr-diff-line.is-hunk")).toHaveLength(1);
    expect(document.querySelectorAll(".cr-diff-line.is-del")).toHaveLength(1);
    expect(document.querySelectorAll(".cr-diff-line.is-add")).toHaveLength(1);
    expect(document.querySelector(".cr-diff [style]")).toBeNull();
  });

  it("跨页证据定位只应用一次，用户仍可切换到其他文件", () => {
    useSessionDiff.mockReturnValue(
      state({
        sessionId: "session-1",
        files: [
          { path: "src/auth.py", status: "modified", additions: 1, deletions: 1, diff: "@@ -1 +1 @@" },
          { path: "src/query.py", status: "modified", additions: 1, deletions: 1, diff: "@@ -2 +2 @@" },
        ],
      }),
    );
    render(<ChangeReviewDiffPanel sessionId="session-1" focusPath="src/auth.py" />);

    const select = screen.getByLabelText("文件") as HTMLSelectElement;
    expect(select.value).toBe("src/auth.py");

    fireEvent.change(select, { target: { value: "src/query.py" } });

    // 证据定位不应把文件下拉框锁死。
    expect((screen.getByLabelText("文件") as HTMLSelectElement).value).toBe("src/query.py");
  });
});

describe("Conflict Workspace", () => {
  it("展示成员、证据与裁决历史，跨会话成员如实标注不可见", () => {
    useChangeReviewSession.mockReturnValue(
      state({
        session: SESSION,
        agents: [],
        findings: [],
        costs: { sessionId: "session-1", totalUsd: 0, agents: [] },
        conflicts: [CONFLICT],
      }),
    );
    useConflictDetail.mockReturnValue(state(CONFLICT_DETAIL));

    render(<ChangeReviewConflictsPage sessionId="session-1" />);

    expect(screen.getByText("SEVERITY_DISAGREEMENT")).toBeTruthy();
    fireEvent.click(screen.getByText("SEVERITY_DISAGREEMENT"));

    expect(screen.getAllByText(/Unverified token/).length).toBeGreaterThan(0);
    expect(screen.getByText(/不属于当前会话，接口不返回其内容/)).toBeTruthy();
    expect(screen.getByText(/确定性裁决历史（0）/)).toBeTruthy();
    expect(screen.getByText(/人工裁决（0）/)).toBeTruthy();
  });

  it("复合路由自动选中冲突组，保留跨页深链", () => {
    useChangeReviewSession.mockReturnValue(
      state({
        session: SESSION,
        agents: [],
        findings: [],
        costs: { sessionId: "session-1", totalUsd: 0, agents: [] },
        conflicts: [CONFLICT],
      }),
    );
    useConflictDetail.mockReturnValue(state(CONFLICT_DETAIL));

    render(<ChangeReviewConflictsPage sessionId="session-1:conflict-1" />);

    expect(useChangeReviewSession).toHaveBeenCalledWith("session-1");
    expect(useConflictDetail).toHaveBeenCalledWith("session-1", "conflict-1");
    expect(screen.getAllByText(/Unverified token/).length).toBeGreaterThan(0);
  });

  it("无冲突组时显示空态", () => {
    useChangeReviewSession.mockReturnValue(
      state({
        session: SESSION,
        agents: [],
        findings: [],
        conflicts: [],
        costs: { sessionId: "session-1", totalUsd: 0, agents: [] },
      }),
    );
    useConflictDetail.mockReturnValue(state(null));
    render(<ChangeReviewConflictsPage sessionId="session-1" />);

    expect(screen.getByText("该会话没有冲突组")).toBeTruthy();
  });

  it("选中的冲突组有 aria-pressed 与选中样式，避免列表没有反馈", () => {
    useChangeReviewSession.mockReturnValue(
      state({
        session: SESSION,
        agents: [],
        findings: [],
        conflicts: [CONFLICT],
        costs: { sessionId: "session-1", totalUsd: 0, agents: [] },
      }),
    );
    useConflictDetail.mockReturnValue(state(CONFLICT_DETAIL));

    render(<ChangeReviewConflictsPage sessionId="session-1" />);
    const row = document.querySelector('[data-conflict-id="conflict-1"]') as HTMLButtonElement;
    expect(row.getAttribute("aria-pressed")).toBe("false");

    fireEvent.click(row);

    expect(row.getAttribute("aria-pressed")).toBe("true");
    expect(row.className).toContain("is-active");
  });

  it("提交人工裁决时携带冲突组版本，409 时提示重新读取", async () => {
    useChangeReviewSession.mockReturnValue(
      state({
        session: SESSION,
        agents: [],
        findings: [],
        costs: { sessionId: "session-1", totalUsd: 0, agents: [] },
        conflicts: [CONFLICT],
      }),
    );
    useConflictDetail.mockReturnValue(state({ ...CONFLICT_DETAIL, status: "open" }));
    arbitrateConflict.mockRejectedValue({
      status: 409,
      detail: { message: "冲突组版本已变化", latest: { version: 4 } },
    });

    render(<ChangeReviewConflictsPage sessionId="session-1" />);
    fireEvent.click(screen.getByText("SEVERITY_DISAGREEMENT"));
    fireEvent.change(screen.getByPlaceholderText(/说明你依据哪些证据/), {
      target: { value: "证据对比后保留安全结论" },
    });
    fireEvent.change(screen.getByDisplayValue("选择一个成员 Finding"), {
      target: { value: "finding-a" },
    });
    fireEvent.click(screen.getByRole("button", { name: "提交裁决" }));

    await waitFor(() =>
      expect(arbitrateConflict).toHaveBeenCalledWith("session-1", "conflict-1", {
        action: "KEEP_MEMBER",
        rationale: "证据对比后保留安全结论",
        expectedVersion: 1,
        canonicalFindingId: "finding-a",
      }),
    );
    await waitFor(() => expect(screen.getByText(/最新版本 4/)).toBeTruthy());
  });

  it("已终结冲突只提供 REOPEN，提交时不携带规范 Finding", async () => {
    useChangeReviewSession.mockReturnValue(
      state({
        session: SESSION,
        agents: [],
        findings: [],
        costs: { sessionId: "session-1", totalUsd: 0, agents: [] },
        conflicts: [CONFLICT],
      }),
    );
    useConflictDetail.mockReturnValue(state({ ...CONFLICT_DETAIL, status: "RESOLVED" }));
    arbitrateConflict.mockResolvedValue({ id: "arb-1" });

    render(<ChangeReviewConflictsPage sessionId="session-1" />);
    fireEvent.click(screen.getByText("SEVERITY_DISAGREEMENT"));

    await waitFor(() => expect(screen.getByRole("option", { name: /重新打开/ })).toBeTruthy());
    expect(screen.queryByRole("option", { name: /保留该成员/ })).toBeNull();

    fireEvent.change(screen.getByPlaceholderText(/说明你依据哪些证据/), {
      target: { value: "需要重新评估" },
    });
    fireEvent.click(screen.getByRole("button", { name: "提交裁决" }));

    await waitFor(() =>
      expect(arbitrateConflict).toHaveBeenCalledWith("session-1", "conflict-1", {
        action: "REOPEN",
        rationale: "需要重新评估",
        expectedVersion: 1,
        canonicalFindingId: null,
      }),
    );
  });

  it("422 状态机拒绝时展示服务端文案并重新读取详情", async () => {
    const detailState = state({ ...CONFLICT_DETAIL, status: "open" });
    useChangeReviewSession.mockReturnValue(
      state({
        session: SESSION,
        agents: [],
        findings: [],
        costs: { sessionId: "session-1", totalUsd: 0, agents: [] },
        conflicts: [CONFLICT],
      }),
    );
    useConflictDetail.mockReturnValue(detailState);
    arbitrateConflict.mockRejectedValue(new ApiError("冲突组状态已变化，请重新读取", 422));

    render(<ChangeReviewConflictsPage sessionId="session-1" />);
    fireEvent.click(screen.getByText("SEVERITY_DISAGREEMENT"));
    fireEvent.change(screen.getByPlaceholderText(/说明你依据哪些证据/), {
      target: { value: "证据对比后保留安全结论" },
    });
    fireEvent.change(screen.getByDisplayValue("选择一个成员 Finding"), {
      target: { value: "finding-a" },
    });
    fireEvent.click(screen.getByRole("button", { name: "提交裁决" }));

    await waitFor(() =>
      expect(screen.getByText("冲突组状态已变化，请重新读取")).toBeTruthy(),
    );
    await waitFor(() => expect(detailState.reload).toHaveBeenCalled());
  });

  it("会话事件进入终态后只刷新一次冲突与会话", async () => {
    const sessionState = state({
      session: SESSION,
      agents: [],
      findings: [],
      conflicts: [CONFLICT],
    });
    useChangeReviewSession.mockReturnValue(sessionState);
    useConflictDetail.mockReturnValue(state(null));
    useChangeReviewEventStream.mockReturnValue({
      events: [
        {
          sequence: 1,
          type: "execution.run.succeeded",
          payload: {},
          createdAt: "2026-12-04T00:01:00Z",
        },
      ],
      connection: "closed",
      error: "",
      lastSequence: 1,
      terminal: true,
      reconnect: vi.fn(),
    });

    const view = render(<ChangeReviewConflictsPage sessionId="session-1" />);
    await waitFor(() => expect(sessionState.reload).toHaveBeenCalledTimes(1));

    view.rerender(<ChangeReviewConflictsPage sessionId="session-1" />);
    await waitFor(() => expect(sessionState.reload).toHaveBeenCalledTimes(1));
  });
});

describe("Human Review 提交", () => {
  function setup() {
    useHumanReviewQueue.mockReturnValue(state(QUEUE));
    useHumanReviewDetail.mockReturnValue(state(REVIEW_DETAIL));
    render(<ChangeReviewHumanReviewPage sessionId="session-1" />);
    fireEvent.click(screen.getByText(/#decision-1|Ambiguous authorization/));
  }

  it("提交成功后分别展示人工结论与验证结果，不把提交等同于 VALIDATED", async () => {
    setup();
    submitHumanVerdict.mockResolvedValue({
      assignment: { ...QUEUE.items[0], status: "APPROVED", version: 4 },
      humanDecision: {
        id: "hd-1",
        decisionId: "decision-1",
        assignmentId: "assignment-1",
        actorUserId: "user-1",
        verdict: "ACCEPT",
        reason: "ok",
        sequence: 1,
        createdAt: "2026-12-04T00:00:00Z",
      },
      history: [],
      validation: { status: "COMPLETED", result: "VALIDATED", validatedDecisionId: "decision-9" },
      replayed: false,
    });

    fireEvent.change(screen.getByPlaceholderText(/说明你依据哪些证据/), {
      target: { value: "证据充分" },
    });
    fireEvent.click(screen.getByRole("button", { name: "提交裁决" }));

    await waitFor(() => expect(submitHumanVerdict).toHaveBeenCalledTimes(1));
    expect(submitHumanVerdict).toHaveBeenCalledWith(
      "session-1",
      "assignment-1",
      { verdict: "ACCEPT", reason: "证据充分", expectedVersion: 3 },
      expect.any(String),
    );
    await waitFor(() =>
      expect(screen.getByText(/人工裁决不等于验证通过/)).toBeTruthy(),
    );
    expect(screen.getByText(/已提交：ACCEPT/)).toBeTruthy();
    // 任务状态是 APPROVED，界面不得显示为 VALIDATED。
    expect(screen.queryByText(/任务状态 VALIDATED/)).toBeNull();
  });

  it("409 时保留输入并提示最新版本", async () => {
    setup();
    submitHumanVerdict.mockRejectedValue({
      status: 409,
      detail: { message: "审核任务版本已变化", latest: { version: 5, status: "APPROVED" } },
    });

    const box = screen.getByPlaceholderText(/说明你依据哪些证据/);
    fireEvent.change(box, { target: { value: "我的理由" } });
    fireEvent.click(screen.getByRole("button", { name: "提交裁决" }));

    await waitFor(() => expect(screen.getByText(/最新版本 5/)).toBeTruthy());
    expect((box as HTMLTextAreaElement).value).toBe("我的理由");
    expect(screen.getByRole("button", { name: "重新读取" })).toBeTruthy();
  });

  it("理由为空时不发请求", async () => {
    setup();
    fireEvent.click(screen.getByRole("button", { name: "提交裁决" }));

    expect(await screen.findByText("审核理由不能为空")).toBeTruthy();
    expect(submitHumanVerdict).not.toHaveBeenCalled();
  });

  it("不可提交时禁用按钮", () => {
    useHumanReviewQueue.mockReturnValue(state(QUEUE));
    useHumanReviewDetail.mockReturnValue(
      state({ ...REVIEW_DETAIL, canSubmit: false, assignment: { ...QUEUE.items[0], status: "APPROVED" } }),
    );
    render(<ChangeReviewHumanReviewPage sessionId="session-1" />);
    fireEvent.click(screen.getByText(/Ambiguous authorization/));

    const button = screen.getByRole("button", { name: "提交裁决" }) as HTMLButtonElement;
    expect(button.disabled).toBe(true);
    expect(screen.getByText("当前状态不允许提交")).toBeTruthy();
  });

  it("撤回任务携带版本与原因，历史来自后端审计接口", async () => {
    useHumanReviewQueue.mockReturnValue(state(QUEUE));
    useHumanReviewDetail.mockReturnValue(state(REVIEW_DETAIL));
    useHumanReviewHistory.mockReturnValue(
      state({
        assignment: QUEUE.items[0],
        humanDecisions: [],
        history: [
          {
            id: "history-1",
            humanDecisionId: "hd-1",
            previousVersion: 2,
            newVersion: 3,
            previousVerdict: null,
            newVerdict: "ACCEPT",
            changedBy: "user-1",
            changeReason: "ok",
            changedAt: "2026-12-04T00:00:00Z",
          },
        ],
        audit: [],
      }),
    );
    withdrawHumanReview.mockResolvedValue({ ...QUEUE.items[0], status: "WITHDRAWN", version: 4 });

    render(<ChangeReviewHumanReviewPage sessionId="session-1" />);
    fireEvent.click(screen.getByText(/Ambiguous authorization/));

    expect(screen.getByText(/v2 → v3/)).toBeTruthy();

    fireEvent.change(screen.getByPlaceholderText(/说明为什么撤回/), {
      target: { value: "任务指派有误" },
    });
    fireEvent.click(screen.getByRole("button", { name: "撤回任务" }));

    await waitFor(() =>
      expect(withdrawHumanReview).toHaveBeenCalledWith("session-1", "assignment-1", {
        expectedVersion: 3,
        reason: "任务指派有误",
      }),
    );
    await waitFor(() => expect(screen.getByText(/已撤回该审核任务/)).toBeTruthy());
  });

  it("撤回原因为空时不发请求", async () => {
    useHumanReviewQueue.mockReturnValue(state(QUEUE));
    useHumanReviewDetail.mockReturnValue(state(REVIEW_DETAIL));

    render(<ChangeReviewHumanReviewPage sessionId="session-1" />);
    fireEvent.click(screen.getByText(/Ambiguous authorization/));
    fireEvent.click(screen.getByRole("button", { name: "撤回任务" }));

    expect(await screen.findByText("撤回原因不能为空")).toBeTruthy();
    expect(withdrawHumanReview).not.toHaveBeenCalled();
  });

  it("撤回成功后不再展示已过期的提交结果", async () => {
    useHumanReviewQueue.mockReturnValue(state(QUEUE));
    useHumanReviewDetail.mockReturnValue(state(REVIEW_DETAIL));
    submitHumanVerdict.mockResolvedValue({
      assignment: { ...QUEUE.items[0], status: "APPROVED", version: 4 },
      humanDecision: {
        id: "hd-1",
        decisionId: "decision-1",
        assignmentId: "assignment-1",
        actorUserId: "user-1",
        verdict: "ACCEPT",
        reason: "ok",
        sequence: 1,
        createdAt: "2026-12-04T00:00:00Z",
      },
      history: [],
      validation: { status: "NOT_TRIGGERED", reason: "仅 ACCEPT 触发" },
      replayed: false,
    });
    withdrawHumanReview.mockResolvedValue({ ...QUEUE.items[0], status: "WITHDRAWN", version: 5 });

    render(<ChangeReviewHumanReviewPage sessionId="session-1" />);
    fireEvent.click(screen.getByText(/Ambiguous authorization/));

    fireEvent.change(screen.getByPlaceholderText(/说明你依据哪些证据/), {
      target: { value: "证据充分" },
    });
    fireEvent.click(screen.getByRole("button", { name: "提交裁决" }));
    await waitFor(() => expect(screen.getByText(/已提交：ACCEPT/)).toBeTruthy());

    fireEvent.change(screen.getByPlaceholderText(/说明为什么撤回/), {
      target: { value: "任务指派有误" },
    });
    fireEvent.click(screen.getByRole("button", { name: "撤回任务" }));

    await waitFor(() => expect(screen.getByText(/已撤回该审核任务/)).toBeTruthy());
    // 撤回后旧的任务状态已过时，不能再同时显示「已提交 · APPROVED」。
    expect(screen.queryByText(/已提交：ACCEPT/)).toBeNull();
  });

  it("切换审核任务后使用新的幂等键，避免把上一个任务的结果重放", async () => {
    const second = {
      ...QUEUE.items[0],
      id: "assignment-2",
      decisionId: "decision-2",
      findingTitle: "第二个审核任务",
    };
    useHumanReviewQueue.mockReturnValue(state({ ...QUEUE, items: [QUEUE.items[0], second] }));
    useHumanReviewDetail.mockImplementation((_sid: unknown, assignmentId: unknown) =>
      state(assignmentId === "assignment-2" ? { ...REVIEW_DETAIL, assignment: second } : REVIEW_DETAIL),
    );
    submitHumanVerdict
      .mockRejectedValueOnce(new Error("网络失败"))
      .mockResolvedValueOnce({
        assignment: { ...second, status: "APPROVED", version: 4 },
        humanDecision: {
          id: "hd-2",
          decisionId: "decision-2",
          assignmentId: "assignment-2",
          actorUserId: "user-1",
          verdict: "ACCEPT",
          reason: "ok",
          sequence: 1,
          createdAt: "2026-12-04T00:00:00Z",
        },
        history: [],
        validation: { status: "NOT_TRIGGERED", reason: "仅 ACCEPT 触发" },
        replayed: false,
      });

    render(<ChangeReviewHumanReviewPage sessionId="session-1" />);
    fireEvent.click(document.querySelector('[data-assignment-id="assignment-1"]')!);
    fireEvent.change(screen.getByPlaceholderText(/说明你依据哪些证据/), {
      target: { value: "第一个任务" },
    });
    fireEvent.click(screen.getByRole("button", { name: "提交裁决" }));
    await waitFor(() => expect(screen.getByText("网络失败")).toBeTruthy());

    fireEvent.click(document.querySelector('[data-assignment-id="assignment-2"]')!);
    // 新任务不携带上一个任务的理由。
    expect((screen.getByPlaceholderText(/说明你依据哪些证据/) as HTMLTextAreaElement).value).toBe("");
    fireEvent.change(screen.getByPlaceholderText(/说明你依据哪些证据/), {
      target: { value: "第二个任务" },
    });
    fireEvent.click(screen.getByRole("button", { name: "提交裁决" }));

    await waitFor(() => expect(submitHumanVerdict).toHaveBeenCalledTimes(2));
    const firstKey = submitHumanVerdict.mock.calls[0][3];
    const secondKey = submitHumanVerdict.mock.calls[1][3];
    expect(firstKey).toBeTruthy();
    expect(secondKey).not.toBe(firstKey);
  });
});

describe("Reviewer Execution Trace", () => {
  it("展示 Reviewer、产出 Finding 与 Decision Run 归属", () => {
    useChangeReviewSession.mockReturnValue(
      state({
        session: SESSION,
        agents: [
          {
            id: "agent-1",
            role: "security",
            status: "succeeded",
            findings_count: 1,
            prompt_tokens: 100,
            completion_tokens: 50,
            latency_ms: 1200,
            costUsd: 0.002,
            runId: null,
            completedAt: "2026-12-04T00:00:10Z",
          },
        ],
        findings: [
          {
            id: "finding-1",
            canonicalFindingId: null,
            sourceAgentId: "agent-1",
            sourceAgentRole: "security",
            category: "SECURITY",
            severity: "HIGH",
            title: "Missing authorization",
            description: "d",
            filePath: "src/auth.py",
            startLine: 3,
            endLine: 3,
            quote: "verify(user)",
            confidence: 0.9,
            verificationStatus: "EVIDENCE_VALID",
            reasoning: null,
            recommendation: null,
            status: "validated",
            version: 1,
            reviewerDecision: "CONFIRMED",
            evidence: {},
            rawPayload: {},
            createdAt: "2026-12-04T00:00:00Z",
            updatedAt: "2026-12-04T00:00:00Z",
          },
        ],
        conflicts: [],
        costs: { sessionId: "session-1", totalUsd: 0.002, agents: [] },
      }),
    );
    useDecisionRuns.mockReturnValue(state([RUN]));

    render(<ChangeReviewTracePage sessionId="session-1" />);

    expect(screen.getByText("执行关系")).toBeTruthy();
    expect(document.body.textContent).toContain("Review Session session-");
    expect(document.body.textContent).toContain("├─ security");
    expect(document.body.textContent).toContain("└─ Decision Runs 1 次");
    // Reviewer 改成并行泳道后，耗时、token、成本与 Finding 归属都在同一行。
    expect(screen.getByText("Reviewer 并行泳道")).toBeTruthy();
    expect(document.body.textContent).toContain("1200ms");
    expect(document.body.textContent).toContain("150 tokens");
    expect(document.body.textContent).toContain("Missing authorization");
    expect(screen.queryByText("执行时间线")).toBeNull();
    expect(screen.queryByText("Reviewer 产出的 Finding")).toBeNull();
  });

  it("无 Agent 时显示空态", () => {
    useChangeReviewSession.mockReturnValue(
      state({ session: SESSION, agents: [], findings: [], conflicts: [], costs: { sessionId: "session-1", totalUsd: 0, agents: [] } }),
    );
    useDecisionRuns.mockReturnValue(state([]));
    render(<ChangeReviewTracePage sessionId="session-1" />);

    expect(screen.getByText("该会话没有 Reviewer 执行记录")).toBeTruthy();
  });

  it("长事件流只渲染最近 200 条并说明折叠数量", () => {
    useChangeReviewSession.mockReturnValue(
      state({
        session: SESSION,
        agents: [],
        findings: [],
        conflicts: [],
        costs: { sessionId: "session-1", totalUsd: 0, agents: [] },
      }),
    );
    useDecisionRuns.mockReturnValue(state([]));
    useChangeReviewEventStream.mockReturnValue({
      events: Array.from({ length: 201 }, (_, index) => ({
        sequence: index + 1,
        type: "execution.step.started",
        payload: {},
        createdAt: "2026-12-04T00:00:00Z",
      })),
      connection: "live",
      error: "",
      lastSequence: 201,
      terminal: false,
      reconnect: vi.fn(),
    });

    render(<ChangeReviewTracePage sessionId="session-1" />);

    expect(document.querySelectorAll(".trace-row")).toHaveLength(200);
    expect(screen.getByText(/仅显示最近 200 条事件/)).toBeTruthy();
  });
});
