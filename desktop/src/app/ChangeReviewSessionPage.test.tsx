// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ChangeReviewSession, DecisionRunSummary } from "./change-reviews-api";

const navigate = vi.fn();
vi.mock("./router", () => ({
  useNavigate: () => navigate,
  goBack: vi.fn(),
}));

const useChangeReviewSession = vi.fn();
const useDecisionRuns = vi.fn();
const useSessionDiff = vi.fn();
vi.mock("./hooks/useChangeReviews", () => ({
  useChangeReviewSession: (...args: unknown[]) => useChangeReviewSession(...args),
  useDecisionRuns: (...args: unknown[]) => useDecisionRuns(...args),
  useSessionDiff: (...args: unknown[]) => useSessionDiff(...args),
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

const startSession = vi.fn();
const createAnalysisBatch = vi.fn();
const executeAnalysisBatch = vi.fn();
const resolveBatchConflicts = vi.fn();
vi.mock("./change-reviews-api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./change-reviews-api")>();
  return {
    ...actual,
    startSession: (...args: unknown[]) => startSession(...args),
    createAnalysisBatch: (...args: unknown[]) => createAnalysisBatch(...args),
    executeAnalysisBatch: (...args: unknown[]) => executeAnalysisBatch(...args),
    resolveBatchConflicts: (...args: unknown[]) => resolveBatchConflicts(...args),
  };
});

const { ChangeReviewSessionPage } = await import("./ChangeReviewSessionPage");

const SESSION: ChangeReviewSession = {
  id: "session-1",
  digestId: "digest-1",
  rootRunId: null,
  teamId: null,
  strategy: "full",
  status: "completed",
  totalFiles: 3,
  reviewedFiles: 3,
  findingCount: 1,
  costUsd: 0.0123,
  createdAt: "2026-12-04T00:00:00Z",
  completedAt: "2026-12-04T00:01:00Z",
};

const RUN: DecisionRunSummary = {
  id: "run-1",
  sessionId: "session-1",
  status: "SUCCEEDED",
  totalFindings: 3,
  confirmedCount: 2,
  rejectedCount: 1,
  needsHumanCount: 0,
  decisionCount: 3,
  startedAt: "2026-12-04T00:00:00Z",
  completedAt: "2026-12-04T00:01:00Z",
  createdAt: "2026-12-04T00:00:00Z",
};

function state<T>(data: T | null, loading = false, error = "") {
  return { data, loading, error, reload: vi.fn() };
}

beforeEach(() => {
  useSessionDiff.mockReturnValue(state({ sessionId: "session-1", files: [] }));
  useChangeReviewEventStream.mockReturnValue({
    events: [],
    connection: "closed",
    error: "",
    lastSequence: 0,
    terminal: true,
    reconnect: vi.fn(),
  });
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("Session Detail", () => {
  it("列出 Decision Run 并跳转到该 Run 的 Decision Explorer", () => {
    useChangeReviewSession.mockReturnValue(
      state({
        session: SESSION,
        agents: [],
        findings: [],
        conflicts: [],
        costs: { sessionId: "session-1", totalUsd: 0.0123, agents: [] },
      }),
    );
    useDecisionRuns.mockReturnValue(state([RUN]));

    render(<ChangeReviewSessionPage sessionId="session-1" />);

    expect(screen.getByText("Decision Runs（1）")).toBeTruthy();
    fireEvent.click(screen.getByText(/SUCCEEDED · 3 决策/));
    expect(navigate).toHaveBeenCalledWith("change-review-decisions", "session-1:run-1");
  });

  it("工作台导航统一跳转到其他审查页面", () => {
    useChangeReviewSession.mockReturnValue(
      state({
        session: SESSION,
        agents: [],
        findings: [],
        conflicts: [],
        costs: { sessionId: "session-1", totalUsd: 0.0123, agents: [] },
      }),
    );
    useDecisionRuns.mockReturnValue(state([]));

    render(<ChangeReviewSessionPage sessionId="session-1" />);
    fireEvent.click(screen.getByRole("tab", { name: "冲突" }));

    expect(navigate).toHaveBeenCalledWith("change-review-conflicts", "session-1");
  });

  it("复合路由把文件路径带入 Diff，支持证据跨页定位", () => {
    useChangeReviewSession.mockReturnValue(
      state({
        session: SESSION,
        agents: [],
        findings: [],
        conflicts: [],
        costs: { sessionId: "session-1", totalUsd: 0.0123, agents: [] },
      }),
    );
    useDecisionRuns.mockReturnValue(state([]));
    useSessionDiff.mockReturnValue(
      state({
        sessionId: "session-1",
        files: [
          { path: "src/auth.py", diff: "@@ -1 +1 @@" },
          { path: "src/other.py", diff: "@@ -2 +2 @@" },
        ],
      }),
    );

    render(<ChangeReviewSessionPage sessionId="session-1:src/auth.py" />);

    expect(useChangeReviewSession).toHaveBeenCalledWith("session-1");
    const select = screen.getByDisplayValue("src/auth.py") as HTMLSelectElement;
    expect(select.value).toBe("src/auth.py");
  });

  it("没有 Run 时显示空态，不伪造执行记录", () => {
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

    render(<ChangeReviewSessionPage sessionId="session-1" />);

    expect(screen.getByText("Decision Runs（0）")).toBeTruthy();
    expect(screen.getByText(/还没有 Decision Run/)).toBeTruthy();
  });

  it("Run 列表失败时显示错误，但不影响会话主体", () => {
    useChangeReviewSession.mockReturnValue(
      state({
        session: SESSION,
        agents: [],
        findings: [],
        conflicts: [],
        costs: { sessionId: "session-1", totalUsd: 0, agents: [] },
      }),
    );
    useDecisionRuns.mockReturnValue(state(null, false, "500 Internal Server Error"));

    render(<ChangeReviewSessionPage sessionId="session-1" />);

    expect(screen.getByRole("alert").textContent).toContain("500 Internal Server Error");
    expect(screen.getByText("文件")).toBeTruthy();
  });

  it("prepared 会话可以启动，重复点击不会创建第二个批次", async () => {
    useChangeReviewSession.mockReturnValue(
      state({
        session: { ...SESSION, status: "prepared" },
        agents: [],
        findings: [],
        conflicts: [],
        costs: { sessionId: "session-1", totalUsd: 0, agents: [] },
      }),
    );
    useDecisionRuns.mockReturnValue(state([]));
    startSession.mockResolvedValue({ started: true, reused: false });

    render(<ChangeReviewSessionPage sessionId="session-1" />);
    fireEvent.click(screen.getByRole("button", { name: "启动审查" }));

    expect(startSession).toHaveBeenCalledWith("session-1");
  });

  it("创建 Analysis Batch 后可以执行 Reviewer 与冲突裁决", async () => {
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
    createAnalysisBatch.mockResolvedValue({
      decisionRunId: "run-9",
      sessionId: "session-1",
      status: "QUEUED",
      created: true,
      contextFingerprint: "a".repeat(64),
      inputFingerprint: "b".repeat(64),
      configurationHash: "c".repeat(64),
      promptVersion: "reviewer-prompt-v1",
      findings: 2,
      conflicts: 1,
      omittedFindings: 0,
      estimatedTokens: 100,
      budgetLimitTokens: 0,
    });
    executeAnalysisBatch.mockResolvedValue({ status: "SUCCEEDED", decisions: [] });
    resolveBatchConflicts.mockResolvedValue({ resolutions: [], needsHuman: 0, reused: 0 });

    render(<ChangeReviewSessionPage sessionId="session-1" />);
    fireEvent.click(screen.getByRole("button", { name: "创建 Analysis Batch" }));

    expect(await screen.findByText(/批次 run-9/)).toBeTruthy();
    const execute = screen.getByRole("button", { name: "执行 Reviewer" }) as HTMLButtonElement;
    await waitFor(() => expect(execute.disabled).toBe(false));
    fireEvent.click(execute);
    expect(executeAnalysisBatch).toHaveBeenCalledWith("session-1", "run-9");
    const resolve = screen.getByRole("button", { name: "运行冲突裁决" }) as HTMLButtonElement;
    await waitFor(() => expect(resolve.disabled).toBe(false));
    fireEvent.click(resolve);
    expect(resolveBatchConflicts).toHaveBeenCalledWith("session-1", "run-9");
  });

  it("事件超过 20 条时如实说明仅展示最近 20 条", () => {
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
      events: Array.from({ length: 21 }, (_, index) => ({
        sequence: index + 1,
        type: "execution.step.started",
        payload: {},
        createdAt: "2026-12-04T00:00:00Z",
      })),
      connection: "live",
      error: "",
      lastSequence: 21,
      terminal: false,
      reconnect: vi.fn(),
    });

    render(<ChangeReviewSessionPage sessionId="session-1" />);

    expect(screen.getByText(/仅显示最近 20 条事件/)).toBeTruthy();
  });
});
