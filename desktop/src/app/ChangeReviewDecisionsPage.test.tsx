// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { DecisionRecord, DecisionRunSummary } from "./change-reviews-api";

const navigate = vi.fn();
vi.mock("./router", () => ({
  useNavigate: () => navigate,
  goBack: vi.fn(),
}));

const useDecisionList = vi.fn();
const useDecisionRuns = vi.fn();
vi.mock("./hooks/useChangeReviews", () => ({
  useDecisionList: (...args: unknown[]) => useDecisionList(...args),
  useDecisionRuns: (...args: unknown[]) => useDecisionRuns(...args),
}));

const { ChangeReviewDecisionsPage } = await import("./ChangeReviewDecisionsPage");

const RUN: DecisionRunSummary = {
  id: "run-1",
  sessionId: "session-1",
  status: "SUCCEEDED",
  totalFindings: 2,
  confirmedCount: 1,
  rejectedCount: 1,
  needsHumanCount: 0,
  decisionCount: 2,
  startedAt: "2026-12-04T00:00:00Z",
  completedAt: "2026-12-04T00:01:00Z",
  createdAt: "2026-12-04T00:00:00Z",
};

function record(partial: Partial<DecisionRecord> & { id: string }): DecisionRecord {
  return {
    decisionRunId: "run-1",
    findingId: "finding-1",
    verdict: "CONFIRMED",
    severity: "HIGH",
    confidence: 0.9,
    stage: "PROPOSED",
    reviewerExecutionId: null,
    canonicalFindingId: null,
    reasoningSummary: "",
    sequence: 1,
    createdAt: "2026-12-04T00:00:00Z",
    ...partial,
  };
}

function state<T>(data: T | null, loading = false, error = "") {
  return { data, loading, error, reload: vi.fn() };
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("Decision Explorer", () => {
  it("未选 Run 时先要求选择，不直接请求决策列表", () => {
    useDecisionRuns.mockReturnValue(state([RUN]));
    useDecisionList.mockReturnValue(state(null));

    render(<ChangeReviewDecisionsPage routeId="session-1" />);

    expect(useDecisionList).toHaveBeenCalledWith("session-1", null);
    expect(screen.getByText("请选择一个 Decision Run")).toBeTruthy();
    expect(screen.getByText(/该会话共有 1 次 Reviewer 执行/)).toBeTruthy();
  });

  it("选择 Run 后跳转到复合路由", () => {
    useDecisionRuns.mockReturnValue(state([RUN]));
    useDecisionList.mockReturnValue(state([]));

    render(<ChangeReviewDecisionsPage routeId="session-1" />);

    fireEvent.change(screen.getByRole("combobox"), { target: { value: "run-1" } });
    expect(navigate).toHaveBeenCalledWith("change-review-decisions", "session-1:run-1");
  });

  it("按阶段筛选只作用于已加载数据，并如实给出计数", () => {
    useDecisionRuns.mockReturnValue(state([RUN]));
    useDecisionList.mockReturnValue(
      state([
        record({ id: "d1", stage: "PROPOSED", sequence: 1 }),
        record({ id: "d2", stage: "VALIDATED", sequence: 2 }),
      ]),
    );

    render(<ChangeReviewDecisionsPage routeId="session-1:run-1" />);

    expect(screen.getByText("决策（2）")).toBeTruthy();
    const [, stageSelect] = screen.getAllByRole("combobox");
    fireEvent.change(stageSelect, { target: { value: "VALIDATED" } });
    expect(screen.getByText("决策（1）")).toBeTruthy();
    expect(screen.queryByText(/Decision d1/)).toBeNull();
  });

  it("点击决策进入详情", () => {
    useDecisionRuns.mockReturnValue(state([RUN]));
    useDecisionList.mockReturnValue(state([record({ id: "decision-1" })]));

    render(<ChangeReviewDecisionsPage routeId="session-1:run-1" />);

    fireEvent.click(screen.getByRole("button", { name: "查看决策 decision-1" }));
    expect(navigate).toHaveBeenCalledWith("change-review-decision", "session-1:decision-1");
  });

  it("API 错误显示可重试错误", () => {
    useDecisionRuns.mockReturnValue(state([RUN]));
    useDecisionList.mockReturnValue(state(null, false, "403 Forbidden"));

    render(<ChangeReviewDecisionsPage routeId="session-1:run-1" />);

    expect(screen.getByRole("alert").textContent).toContain("403 Forbidden");
    expect(screen.getByRole("button", { name: "重试" })).toBeTruthy();
  });

  it("路由切换到另一个会话时同步 Session 输入框", () => {
    useDecisionRuns.mockReturnValue(state([RUN]));
    useDecisionList.mockReturnValue(state([]));

    const view = render(<ChangeReviewDecisionsPage routeId="session-1" />);
    expect((screen.getByLabelText("Session ID") as HTMLInputElement).value).toBe("session-1");

    view.rerender(<ChangeReviewDecisionsPage routeId="session-2" />);

    expect((screen.getByLabelText("Session ID") as HTMLInputElement).value).toBe("session-2");
  });
});
