// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { DecisionDetailResponse, DecisionRecord } from "./change-reviews-api";

const navigate = vi.fn();
vi.mock("./router", () => ({
  useNavigate: () => navigate,
  goBack: vi.fn(),
}));

const useDecisionDetail = vi.fn();
const useDecisionList = vi.fn();
vi.mock("./hooks/useChangeReviews", () => ({
  useDecisionDetail: (...args: unknown[]) => useDecisionDetail(...args),
  useDecisionList: (...args: unknown[]) => useDecisionList(...args),
}));

const { ChangeReviewDecisionPage } = await import("./ChangeReviewDecisionPage");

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

function detail(overrides: Partial<DecisionDetailResponse> = {}): DecisionDetailResponse {
  return {
    decision: record({ id: "decision-validated", stage: "VALIDATED", sequence: 2 }),
    finding: {
      id: "finding-1",
      category: "SECURITY",
      severity: "HIGH",
      title: "Token signature is not verified",
      description: "diff shows an unverified token",
      filePath: "src/auth.py",
      startLine: 2,
      endLine: 2,
      quote: "return token != None",
      verificationStatus: "EVIDENCE_VALID",
    },
    evidence: [],
    reviewerExecution: null,
    conflictResolutions: [],
    humanDecisions: [],
    validationHistory: [],
    sourceDecisionId: "decision-proposed",
    history: [
      {
        kind: "DECISION",
        sourceId: "decision-validated",
        sequence: 2,
        createdBy: null,
        createdAt: "2026-12-04T00:00:00Z",
        stage: "VALIDATED",
      },
    ],
    ...overrides,
  };
}

function mockState<T>(data: T | null, loading = false, error = "") {
  return { data, loading, error, reload: vi.fn() };
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("Decision Detail 渲染", () => {
  it("VALIDATED 行没有自带验证历史时，指向源 PROPOSED 决策而不是编造记录", () => {
    useDecisionDetail.mockReturnValue(mockState(detail()));
    useDecisionList.mockReturnValue(
      mockState([
        record({ id: "decision-proposed", stage: "PROPOSED", sequence: 1 }),
        record({ id: "decision-validated", stage: "VALIDATED", sequence: 2 }),
      ]),
    );

    render(<ChangeReviewDecisionPage routeId="session-1:decision-validated" />);

    expect(screen.getByText(/验证运行记录挂在被验证的源决策/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "查看源决策的验证历史" })).toBeTruthy();
    expect(screen.queryByText(/暂无验证运行记录/)).toBeNull();
  });

  it("证据为空时显示空态，不伪造证据", () => {
    useDecisionDetail.mockReturnValue(mockState(detail()));
    useDecisionList.mockReturnValue(mockState([]));

    render(<ChangeReviewDecisionPage routeId="session-1:decision-validated" />);

    expect(screen.getByText(/该决策没有关联证据记录/)).toBeTruthy();
    expect(screen.getByText("2 · Evidence（0）")).toBeTruthy();
  });

  it("多条证据逐条展示来源与定位", () => {
    useDecisionDetail.mockReturnValue(
      mockState(
        detail({
          evidence: [
            {
              id: "ev-1",
              filePath: "src/auth.py",
              startLine: 2,
              endLine: 2,
              quote: "return token != None",
              type: "diff",
              validationStatus: "VALID",
              excerptHash: "b".repeat(64),
            },
            {
              id: "ev-2",
              filePath: "src/auth.py",
              startLine: 9,
              endLine: 9,
              quote: "verifySignature(token)",
              type: "diff",
              validationStatus: "VALID",
              excerptHash: null,
            },
          ],
        }),
      ),
    );
    useDecisionList.mockReturnValue(mockState([]));

    render(<ChangeReviewDecisionPage routeId="session-1:decision-validated" />);

    expect(screen.getByText("2 · Evidence（2）")).toBeTruthy();
    // Finding 与 Evidence 都会展示同一文件位置，这里只断言证据行确实逐条渲染。
    expect(screen.getAllByText(/src\/auth.py:2/).length).toBeGreaterThan(1);
    expect(screen.getByText(/src\/auth.py:9/)).toBeTruthy();
  });

  it("API 错误显示可重试的错误，且不渲染决策正文", () => {
    useDecisionDetail.mockReturnValue(mockState(null, false, "404 Not Found"));
    useDecisionList.mockReturnValue(mockState([]));

    render(<ChangeReviewDecisionPage routeId="session-1:decision-validated" />);

    expect(screen.getByRole("alert").textContent).toContain("404 Not Found");
    expect(screen.getByRole("button", { name: "重试" })).toBeTruthy();
    expect(screen.queryByText("1 · Finding")).toBeNull();
  });

  it("缺少路由参数时不发请求，提示从 Explorer 进入", () => {
    useDecisionDetail.mockReturnValue(mockState(null));
    useDecisionList.mockReturnValue(mockState([]));

    render(<ChangeReviewDecisionPage routeId={null} />);

    expect(useDecisionDetail).toHaveBeenCalledWith(null, null);
    expect(screen.getByText(/缺少 Session ID 或 Decision ID/)).toBeTruthy();
  });
});
