// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import type { ReviewReport } from "./change-reviews-api";

const navigate = vi.fn();
vi.mock("./router", () => ({
  useNavigate: () => navigate,
  goBack: vi.fn(),
}));

const useReviewReport = vi.fn();
vi.mock("./hooks/useChangeReviews", () => ({
  useReviewReport: (...args: unknown[]) => useReviewReport(...args),
}));

const { ChangeReviewReportPage, buildMarkdown } = await import("./ChangeReviewReportPage");

const REPORT: ReviewReport = {
  session: {
    id: "session-1",
    digestId: "digest-1",
    rootRunId: "run-root",
    strategy: "full",
    status: "completed",
    totalFiles: 2,
    reviewedFiles: 2,
    findingCount: 1,
    costUsd: 0.02,
    summary: {},
    createdAt: "2026-12-04T00:00:00Z",
    completedAt: "2026-12-04T00:01:00Z",
  },
  digest: {
    id: "digest-1",
    branch: "feat/review",
    signature: "sig-1",
    stats: {},
    fileCount: 2,
    batchCount: 1,
    status: "reviewed",
    createdAt: "2026-12-04T00:00:00Z",
    updatedAt: "2026-12-04T00:00:00Z",
  },
  agents: [
    {
      id: "agent-1",
      role: "security",
      status: "succeeded",
      findingsCount: 1,
      filesCount: 1,
      promptTokens: 100,
      completionTokens: 50,
      latencyMs: 1200,
      costUsd: 0.002,
      error: "",
      skipReason: "",
      modelProfileId: "",
      completedAt: "2026-12-04T00:00:10Z",
    },
  ],
  findings: [
    {
      id: "finding-1",
      canonicalFindingId: null,
      sourceAgentRole: "security",
      category: "SECURITY",
      severity: "HIGH",
      title: "缺少租户归属校验",
      description: "d",
      filePath: "services/auth.py",
      startLine: 1,
      endLine: 1,
      quote: "user = repository.get(resource_id)",
      confidence: 0.9,
      verificationStatus: "EVIDENCE_VALID",
      status: "validated",
      version: 1,
      createdAt: "2026-12-04T00:00:05Z",
    },
  ],
  decisionRuns: [],
  decisions: [
    {
      id: "decision-1",
      decisionRunId: "run-1",
      findingId: "finding-1",
      verdict: "NEEDS_HUMAN",
      severity: "HIGH",
      confidence: 0.6,
      stage: "PROPOSED",
      reasoningSummary: "需要人工确认",
      sequence: 1,
      createdAt: "2026-12-04T00:00:20Z",
    },
  ],
  evidence: [
    {
      id: "ev-1",
      decisionId: "decision-1",
      filePath: "services/auth.py",
      startLine: 1,
      endLine: 1,
      quote: "user = repository.get(resource_id)",
      type: "diff",
      validationStatus: "VALID",
      excerptHash: null,
    },
  ],
  conflicts: [],
  humanReview: { assignments: [], humanDecisions: [] },
  validations: [],
  reviewerExecutions: [],
  cost: {
    sessionUsd: 0.02,
    agentsUsd: 0.002,
    reviewerExecutionsUsd: 0,
    promptTokens: 100,
    completionTokens: 50,
  },
  timeline: [
    { sequence: 1, type: "execution.run.started", createdAt: "2026-12-04T00:00:00Z", payload: {} },
  ],
  unresolved: {
    needsHumanDecisions: ["decision-1"],
    openConflicts: [],
    openAssignments: [],
    invalidEvidenceFindings: [],
    failedValidations: [],
    failedAgents: [],
  },
};

function state<T>(data: T | null, loading = false, error = "") {
  return { data, loading, error, reload: vi.fn() };
}

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("审查报告", () => {
  it("Markdown 覆盖全部必需分区，并保留来源与版本信息", () => {
    const markdown = buildMarkdown(REPORT);

    expect(markdown).toContain("# 代码变更审查报告");
    expect(markdown).toContain("## Git Revision 与 Digest");
    expect(markdown).toContain("feat/review");
    expect(markdown).toContain("## Reviewer 执行摘要");
    expect(markdown).toContain("## Findings");
    expect(markdown).toContain("缺少租户归属校验");
    expect(markdown).toContain("## Decisions");
    expect(markdown).toContain("需人工裁决");
    expect(markdown).toContain("## Evidence");
    expect(markdown).toContain("## Conflicts");
    expect(markdown).toContain("## Human Review");
    expect(markdown).toContain("## 成本与 Token");
    expect(markdown).toContain("## 执行时间线");
    expect(markdown).toContain("## 未解决问题");
    expect(markdown).toContain("需人工裁决的决策：1");
  });

  it("渲染报告分区并提供导出入口", () => {
    useReviewReport.mockReturnValue(state(REPORT));
    render(<ChangeReviewReportPage sessionId="session-1" />);

    expect(screen.getByText("1 · 基本信息与 Git Revision")).toBeTruthy();
    expect(screen.getByText(/feat\/review/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "导出 Markdown" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "导出 JSON" })).toBeTruthy();
    expect(screen.getByText(/需人工裁决的决策：1/)).toBeTruthy();
  });

  it("加载失败时显示可重试的错误", () => {
    useReviewReport.mockReturnValue(state(null, false, "404 Not Found"));
    render(<ChangeReviewReportPage sessionId="session-1" />);

    expect(screen.getByRole("alert").textContent).toContain("404 Not Found");
    expect(screen.getByRole("button", { name: "重试" })).toBeTruthy();
  });

  it("缺少 Session ID 时不请求报告", () => {
    useReviewReport.mockReturnValue(state(null));
    render(<ChangeReviewReportPage sessionId={null} />);

    expect(useReviewReport).toHaveBeenCalledWith(null);
    expect(screen.getByText(/缺少 Session ID/)).toBeTruthy();
  });
});
