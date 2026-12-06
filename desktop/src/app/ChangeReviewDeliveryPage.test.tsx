// @vitest-environment jsdom
import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type {
  DeliveryAudit,
  DeliveryAuthorizationHistory,
  DeliveryGate,
} from "./change-reviews-api";

const useDeliveryGate = vi.fn();
const useDeliveryAuthorizations = vi.fn();
const useDeliveryApplies = vi.fn();
const useDeliveryCommits = vi.fn();
const useDeliveryAudit = vi.fn();

vi.mock("./hooks/useChangeReviews", () => ({
  useDeliveryGate: (...args: unknown[]) => useDeliveryGate(...args),
  useDeliveryAuthorizations: (...args: unknown[]) => useDeliveryAuthorizations(...args),
  useDeliveryApplies: (...args: unknown[]) => useDeliveryApplies(...args),
  useDeliveryCommits: (...args: unknown[]) => useDeliveryCommits(...args),
  useDeliveryAudit: (...args: unknown[]) => useDeliveryAudit(...args),
}));

vi.mock("./router", () => ({
  useNavigate: () => vi.fn(),
}));

const { ChangeReviewDeliveryPage } = await import("./ChangeReviewDeliveryPage");

function state<T>(data: T | null, loading = false, error = "") {
  return { data, loading, error, reload: vi.fn() };
}

const GATE: DeliveryGate = {
  sessionId: "session-1",
  digestId: "digest-1",
  decisionRunId: "run-1",
  ready: false,
  fingerprint: "f".repeat(64),
  summary: { files: 3, decisions: 2, validated: 1, confirmed: 2 },
  blockers: [
    {
      code: "SESSION_NOT_FINISHED",
      waivable: false,
      count: 1,
      items: ["session-1"],
      detail: "审查会话尚未完成",
    },
    {
      code: "CONFLICTS_OPEN",
      waivable: true,
      count: 2,
      items: ["conflict-a", "conflict-b"],
      detail: "存在未终结的冲突组",
    },
  ],
  evaluatedAt: "2026-12-04T00:01:00Z",
  agentStatuses: [],
  openAssignmentCount: 1,
  authorization: null,
  deliveryGranted: false,
  canAuthorize: true,
  allowedActions: ["APPROVE", "WAIVE", "REJECT"],
};

const AUDIT: DeliveryAudit = {
  sessionId: "session-1",
  digestId: "digest-1",
  gate: {},
  worktree: null,
  counts: { applies: 0, commits: 0, merges: 0, recoveries: 0, cleanups: 0 },
  steps: [],
  consistency: [],
  consistent: true,
  recoverable: [],
};

function authHistory(current: DeliveryAuthorizationHistory["current"]): DeliveryAuthorizationHistory {
  return {
    sessionId: "session-1",
    gateFingerprint: GATE.fingerprint,
    deliveryGranted: Boolean(current),
    current,
    items: current ? [current] : [],
  };
}

beforeEach(() => {
  useDeliveryGate.mockReturnValue(state(GATE));
  useDeliveryAuthorizations.mockReturnValue(state(authHistory(null)));
  useDeliveryApplies.mockReturnValue(state({ sessionId: "session-1", items: [] }));
  useDeliveryCommits.mockReturnValue(state({ sessionId: "session-1", items: [] }));
  useDeliveryAudit.mockReturnValue(state(AUDIT));
});

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe("Delivery Console", () => {
  it("展示真实阻断项，并在没有授权时说明需要人工放行", () => {
    render(<ChangeReviewDeliveryPage sessionId="session-1" />);

    expect(screen.getByText("审查未结束")).toBeTruthy();
    expect(screen.getByText("冲突未终结")).toBeTruthy();
    expect(screen.getByText("可豁免")).toBeTruthy();
    expect(screen.getByText("不可豁免")).toBeTruthy();
    expect(screen.getByText(/尚无授权记录/)).toBeTruthy();
  });

  it("授权指纹与当前门禁不一致时明确标记失效并展示两个指纹", () => {
    const stale = {
      id: "auth-1",
      sessionId: "session-1",
      digestId: "digest-1",
      decisionRunId: "run-1",
      action: "APPROVE",
      gateFingerprint: "a".repeat(64),
      waivedBlockers: [],
      reason: "人工确认",
      actorUserId: "user-1",
      requestId: null,
      requestHash: "b".repeat(64),
      createdAt: "2026-12-04T00:00:00Z",
    };
    useDeliveryGate.mockReturnValue(
      state({ ...GATE, authorization: stale, deliveryGranted: true }),
    );
    useDeliveryAuthorizations.mockReturnValue(state(authHistory(stale)));

    render(<ChangeReviewDeliveryPage sessionId="session-1" />);

    expect(screen.getByText(/授权已失效/)).toBeTruthy();
    expect(screen.getByText("a".repeat(12))).toBeTruthy();
    expect(screen.getAllByText("f".repeat(64)).length).toBeGreaterThan(0);
  });

  it("没有会话 ID 时不发起请求", () => {
    render(<ChangeReviewDeliveryPage sessionId={null} />);

    expect(screen.getByText("缺少 Session ID")).toBeTruthy();
    expect(useDeliveryGate).toHaveBeenCalledWith(null);
  });
});
